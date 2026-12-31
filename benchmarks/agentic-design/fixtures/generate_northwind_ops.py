"""Generate the synthetic unseen 8-page 'Northwind Ops' PBIP fixture (Issue #220).

Design goals:
- 100% fictional logistics data via DAX calculated DATATABLE partitions so Power BI
  Desktop populates live values immediately without external databases or ABF caches.
- Light Executive Slate palette (distinct from dark-theme fixtures).
- 6 editable pages (Executive, Dense Ops, Fleet, Service, Profitability, Regional Cost)
  plus 2 protected untouched pages (Finance Sign-Off, Compliance Audit).
- Includes BOTH static cross-page PBIR defects (color inversions, 5-color hub bars,
  fitToContent tables, fractional positions, corner/gridline/padding drift, split header)
  AND 3 render-only visual defects invisible to static metadata scanners (R1 truncated
  bloated title + flattened 0..3000 Y-axis; R2 ceiling-pinned 0..100% Y-axis + redundant
  all-detail donut labels alongside legend; R3 microscopic 8pt P&L table font).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import uuid

REPORT_NAME = "Northwind Ops"
THEME_NAME = "NorthwindSlateLight.json"
THEME_FILENAME = "NorthwindSlateLight.json"
EDITABLE_PAGES = (
    ("01_Exec_Summary", "Executive Summary"),
    ("02_Ops_Dispatch", "Ops Dispatch"),
    ("03_Fleet_Capacity", "Fleet Capacity"),
    ("04_Service_Levels", "Service Levels"),
    ("05_Line_Profitability", "Line Profitability"),
    ("06_Regional_Cost", "Regional Cost"),
)
PROTECTED_PAGES = ("07_Protected_Finance", "08_Protected_Compliance")

THEME_DOC = {
    "name": THEME_NAME,
    "dataColors": [
        "#1E4E79",
        "#2A9D8F",
        "#D96B43",
        "#6C7A89",
        "#8E6C88",
        "#B08D57",
        "#4E79A7",
        "#59A14F",
    ],
    "background": "#F7F9FC",
    "foreground": "#1A2433",
    "tableAccent": "#1E4E79",
    "visualStyles": {
        "*": {
            "*": {
                "background": [{"color": {"solid": {"color": "#FFFFFF"}}, "transparency": 0}],
                "border": [{"show": True, "color": {"solid": {"color": "#D6DFE8"}}, "radius": 8}],
            }
        },
        "page": {
            "*": {
                "background": [{"color": {"solid": {"color": "#F3F6FA"}}, "transparency": 0}],
            }
        },
    },
}


def _lit(val: str) -> dict:
    return {"expr": {"Literal": {"Value": val}}}


def _color_hex(h: str) -> dict:
    return {"solid": {"color": _lit(f"'{h}'")}}


def _color_theme(cid: int) -> dict:
    return {"solid": {"color": {"expr": {"ThemeDataColor": {"ColorId": cid, "Percent": 0}}}}}


def _col_field(entity: str, prop: str) -> dict:
    return {"Column": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def _meas_field(entity: str, prop: str) -> dict:
    return {"Measure": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def _dp_pin(entity: str, prop: str, lit_val: str, cid: int) -> dict:
    return {
        "properties": {"fill": _color_theme(cid)},
        "selector": {
            "data": [{
                "scopeId": {
                    "Comparison": {
                        "ComparisonKind": 0,
                        "Left": _col_field(entity, prop),
                        "Right": {"Literal": {"Value": f"'{lit_val}'"}},
                    }
                }
            }]
        },
    }


def _border(radius: int = 8, show: bool = True) -> list[dict]:
    return [{
        "properties": {
            "show": _lit("true" if show else "false"),
            "color": _color_hex("#D6DFE8"),
            "radius": _lit(f"{radius}D"),
        }
    }]


def _padding(px: int = 8) -> list[dict]:
    return [{"properties": {s: _lit(f"{px}D") for s in ("top", "right", "bottom", "left")}}]


def _title_vco(text: str, size: int = 12, show: bool = True) -> list[dict]:
    return [{
        "properties": {
            "show": _lit("true" if show else "false"),
            "text": _lit(f"'{text}'"),
            "fontFamily": _lit("'Segoe UI Semibold'"),
            "fontSize": _lit(f"{size}D"),
            "fontColor": _color_hex("#1A2433"),
        }
    }]


def _textbox(
    vid: str,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    subtitle: str | None = None,
    title_size: int = 24,
) -> dict:
    paras = [{
        "textRuns": [{
            "value": title,
            "textStyle": {
                "fontFamily": "Segoe UI Semibold",
                "fontSize": f"{title_size}px",
                "color": "#1A2433",
                "fontWeight": "bold",
            },
        }],
        "horizontalTextAlignment": "left",
    }]
    if subtitle is not None:
        paras.append({
            "textRuns": [{
                "value": subtitle,
                "textStyle": {"fontFamily": "Segoe UI", "fontSize": "12px", "color": "#526277"},
            }],
            "horizontalTextAlignment": "left",
        })
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": vid,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 1000, "tabOrder": 1000},
        "visual": {
            "visualType": "textbox",
            "objects": {"general": [{"properties": {"paragraphs": paras}}]},
            "visualContainerObjects": {
                "background": [{"properties": {"show": _lit("false")}}],
                "border": _border(0, show=False),
                "padding": _padding(0),
            },
        },
    }


def _slicer(vid: str, x: float, y: float, w: float, h: float, entity: str, prop: str, label: str) -> dict:
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": vid,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 1500, "tabOrder": 1500},
        "visual": {
            "visualType": "slicer",
            "query": {
                "queryState": {
                    "Values": {
                        "projections": [{
                            "field": _col_field(entity, prop),
                            "queryRef": f"{entity}.{prop}",
                            "nativeQueryRef": prop,
                        }]
                    }
                }
            },
            "objects": {
                "data": [{"properties": {"mode": _lit("'Dropdown'")}}],
                "header": [{
                    "properties": {
                        "show": _lit("true"),
                        "text": _lit(f"'{label}'"),
                        "textSize": _lit("10D"),
                        "fontColor": _color_hex("#1A2433"),
                    }
                }],
            },
            "visualContainerObjects": {
                "background": [{"properties": {"show": _lit("true"), "color": _color_hex("#FFFFFF")}}],
                "border": _border(8),
                "padding": _padding(4),
            },
        },
    }


def _kpi_card(
    vid: str,
    x: float,
    y: float,
    w: float,
    h: float,
    measure: str,
    title: str,
    *,
    radius: int = 8,
    bold: bool | None = True,
) -> dict:
    label_props: dict = {
        "fontFamily": _lit("'Segoe UI Semibold'"),
        "fontSize": _lit("24D"),
        "color": _color_hex("#1A2433"),
    }
    if bold is not None:
        label_props["bold"] = _lit("true" if bold else "false")
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": vid,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 2000, "tabOrder": 2000},
        "visual": {
            "visualType": "card",
            "query": {
                "queryState": {
                    "Values": {
                        "projections": [{
                            "field": _meas_field("Fact Shipments", measure),
                            "queryRef": f"Fact Shipments.{measure}",
                            "nativeQueryRef": measure,
                        }]
                    }
                }
            },
            "objects": {
                "labels": [{"properties": label_props}],
                "categoryLabels": [{"properties": {"show": _lit("false")}}],
            },
            "visualContainerObjects": {
                "title": _title_vco(title, size=11),
                "background": [{"properties": {"show": _lit("true"), "color": _color_hex("#FFFFFF")}}],
                "border": _border(radius),
            },
        },
    }


def _bar_chart(
    vid: str,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    vtype: str = "clusteredBarChart",
    cat_entity: str,
    cat_prop: str,
    measure: str,
    title: str,
    pins: list[tuple[str, int]] | None = None,
    solid_grid: bool = True,
    radius: int = 8,
    pad: int | None = 8,
) -> dict:
    va_props: dict = {
        "show": _lit("true"),
        "showAxisTitle": _lit("false"),
        "labelColor": _color_hex("#526277"),
    }
    if solid_grid:
        va_props["gridlineShow"] = _lit("true")
        va_props["gridlineStyle"] = _lit("'solid'")
        va_props["gridlineColor"] = _color_hex("#E4EBF2")
    objs: dict = {
        "categoryAxis": [{"properties": {"show": _lit("true"), "showAxisTitle": _lit("false"), "labelColor": _color_hex("#1A2433")}}],
        "valueAxis": [{"properties": va_props}],
        "labels": [{"properties": {"show": _lit("true"), "color": _color_hex("#1A2433"), "fontSize": _lit("10D")}}],
    }
    if pins:
        dp = [{"properties": {"defaultColor": _color_theme(2)}}]
        for lit_val, cid in pins:
            dp.append(_dp_pin(cat_entity, cat_prop, lit_val, cid))
        objs["dataPoint"] = dp
    vco: dict = {
        "title": _title_vco(title, size=12),
        "background": [{"properties": {"show": _lit("true"), "color": _color_hex("#FFFFFF")}}],
        "border": _border(radius),
    }
    if pad is not None:
        vco["padding"] = _padding(pad)
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": vid,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 3000, "tabOrder": 3000},
        "visual": {
            "visualType": vtype,
            "query": {
                "queryState": {
                    "Category": {"projections": [{"field": _col_field(cat_entity, cat_prop), "queryRef": f"{cat_entity}.{cat_prop}", "nativeQueryRef": cat_prop}]},
                    "Y": {"projections": [{"field": _meas_field("Fact Shipments", measure), "queryRef": f"Fact Shipments.{measure}", "nativeQueryRef": measure}]},
                }
            },
            "objects": objs,
            "visualContainerObjects": vco,
        },
    }


def _line_chart(
    vid: str,
    x: float,
    y: float,
    w: float,
    h: float,
    measure: str,
    title: str,
    *,
    solid_grid: bool = True,
    y_start: str | None = None,
    y_end: str | None = None,
) -> dict:
    va_props: dict = {"show": _lit("true"), "showAxisTitle": _lit("false"), "labelColor": _color_hex("#526277")}
    if solid_grid:
        va_props["gridlineShow"] = _lit("true")
        va_props["gridlineStyle"] = _lit("'solid'")
        va_props["gridlineColor"] = _color_hex("#E4EBF2")
    if y_start is not None:
        va_props["start"] = _lit(y_start)
    if y_end is not None:
        va_props["end"] = _lit(y_end)
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": vid,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 3000, "tabOrder": 3000},
        "visual": {
            "visualType": "lineChart",
            "query": {
                "queryState": {
                    "Category": {"projections": [{"field": _col_field("Fact Shipments", "MonthLabel"), "queryRef": "Fact Shipments.MonthLabel", "nativeQueryRef": "MonthLabel"}]},
                    "Y": {"projections": [{"field": _meas_field("Fact Shipments", measure), "queryRef": f"Fact Shipments.{measure}", "nativeQueryRef": measure}]},
                }
            },
            "objects": {
                "categoryAxis": [{"properties": {"show": _lit("true"), "showAxisTitle": _lit("false"), "labelColor": _color_hex("#1A2433")}}],
                "valueAxis": [{"properties": va_props}],
            },
            "visualContainerObjects": {
                "title": _title_vco(title, size=12),
                "background": [{"properties": {"show": _lit("true"), "color": _color_hex("#FFFFFF")}}],
                "border": _border(8),
                "padding": _padding(8),
            },
        },
    }


def _donut_chart(
    vid: str,
    x: float,
    y: float,
    w: float,
    h: float,
    cat_entity: str,
    cat_prop: str,
    measure: str,
    title: str,
    *,
    label_style: str | None = None,
    label_size: int = 10,
) -> dict:
    lbl_props: dict = {"show": _lit("true"), "color": _color_hex("#1A2433"), "fontSize": _lit(f"{label_size}D")}
    if label_style is not None:
        lbl_props["labelStyle"] = _lit(f"'{label_style}'")
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": vid,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 3000, "tabOrder": 3000},
        "visual": {
            "visualType": "donutChart",
            "query": {
                "queryState": {
                    "Category": {"projections": [{"field": _col_field(cat_entity, cat_prop), "queryRef": f"{cat_entity}.{cat_prop}", "nativeQueryRef": cat_prop}]},
                    "Y": {"projections": [{"field": _meas_field("Fact Shipments", measure), "queryRef": f"Fact Shipments.{measure}", "nativeQueryRef": measure}]},
                }
            },
            "objects": {
                "labels": [{"properties": lbl_props}],
                "legend": [{"properties": {"show": _lit("true"), "labelColor": _color_hex("#1A2433")}}],
            },
            "visualContainerObjects": {
                "title": _title_vco(title, size=12),
                "background": [{"properties": {"show": _lit("true"), "color": _color_hex("#FFFFFF")}}],
                "border": _border(8),
                "padding": _padding(8),
            },
        },
    }


def _matrix(
    vid: str,
    x: float,
    y: float,
    w: float,
    h: float,
    row_entity: str,
    row_prop: str,
    measures: list[str],
    title: str,
    *,
    col_adj: str = "fitToContent",
    font_size: int | None = None,
) -> dict:
    ch_props: dict = {
        "columnAdjustment": _lit(f"'{col_adj}'"),
        "autoSizeColumnWidth": _lit("true"),
        "fontColor": _color_hex("#1A2433"),
        "backColor": _color_hex("#EDF2F7"),
    }
    val_props: dict = {
        "fontColorPrimary": _color_hex("#1A2433"),
        "fontColorSecondary": _color_hex("#1A2433"),
        "backColorPrimary": _color_hex("#FFFFFF"),
        "backColorSecondary": _color_hex("#F8FAFC"),
    }
    if font_size is not None:
        ch_props["fontSize"] = _lit(f"{font_size}D")
        val_props["fontSize"] = _lit(f"{font_size}D")
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": vid,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 3500, "tabOrder": 3500},
        "visual": {
            "visualType": "pivotTable",
            "query": {
                "queryState": {
                    "Rows": {"projections": [{"field": _col_field(row_entity, row_prop), "queryRef": f"{row_entity}.{row_prop}", "nativeQueryRef": row_prop}]},
                    "Values": {"projections": [{"field": _meas_field("Fact Shipments", m), "queryRef": f"Fact Shipments.{m}", "nativeQueryRef": m} for m in measures]},
                }
            },
            "objects": {
                "columnHeaders": [{"properties": ch_props}],
                "values": [{"properties": val_props}],
            },
            "visualContainerObjects": {
                "title": _title_vco(title, size=12),
                "background": [{"properties": {"show": _lit("true"), "color": _color_hex("#FFFFFF")}}],
                "border": _border(8),
                "padding": _padding(8),
            },
        },
    }


def _write_json(path: pathlib.Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _build_semantic_model(model_root: pathlib.Path) -> None:
    defn = model_root / "definition"
    tables = defn / "tables"
    cultures = defn / "cultures"
    tables.mkdir(parents=True, exist_ok=True)
    cultures.mkdir(parents=True, exist_ok=True)

    _write_json(model_root / "definition.pbism", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.2",
        "settings": {},
    })
    _write_json(model_root / ".platform", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/gitIntegration/platformProperties/2.0.0/schema.json",
        "metadata": {"type": "SemanticModel", "displayName": REPORT_NAME},
        "config": {"version": "2.0", "logicalId": str(uuid.uuid5(uuid.NAMESPACE_DNS, "northwind-ops-model"))},
    })

    (defn / "database.tmdl").write_text("database\n\tcompatibilityLevel: 1606\n", encoding="utf-8")
    (cultures / "en-US.tmdl").write_text("cultureInfo en-US\n", encoding="utf-8")
    (defn / "model.tmdl").write_text(
        "model Model\n"
        "\tculture: en-US\n"
        "\tdefaultPowerBIDataSourceVersion: powerBI_V3\n"
        "\tdiscourageImplicitMeasures\n"
        "\tsourceQueryCulture: en-US\n\n"
        "annotation PBI_ProTooling = [\"DevMode\"]\n\n"
        "ref table 'Dim Hub'\n"
        "ref table 'Dim Service'\n"
        "ref table 'Fact Shipments'\n\n"
        "ref cultureInfo en-US\n",
        encoding="utf-8",
    )
    (defn / "relationships.tmdl").write_text(
        "relationship ship_hub\n"
        "\tfromColumn: 'Fact Shipments'.'HubKey'\n"
        "\ttoColumn: 'Dim Hub'.'HubKey'\n\n"
        "relationship ship_service\n"
        "\tfromColumn: 'Fact Shipments'.'ServiceKey'\n"
        "\ttoColumn: 'Dim Service'.'ServiceKey'\n",
        encoding="utf-8",
    )

    (tables / "Dim Hub.tmdl").write_text(
        "table 'Dim Hub'\n"
        "\tlineageTag: 11111111-1111-1111-1111-111111111101\n\n"
        "\tcolumn HubKey\n\t\tdataType: int64\n\t\tisKey\n\t\tlineageTag: 11111111-1111-1111-1111-111111111102\n\t\tsummarizeBy: none\n\t\tsourceColumn: [HubKey]\n\n"
        "\tcolumn HubName\n\t\tdataType: string\n\t\tlineageTag: 11111111-1111-1111-1111-111111111103\n\t\tsummarizeBy: none\n\t\tsourceColumn: [HubName]\n\n"
        "\tcolumn Region\n\t\tdataType: string\n\t\tlineageTag: 11111111-1111-1111-1111-111111111104\n\t\tsummarizeBy: none\n\t\tsourceColumn: [Region]\n\n"
        "\tpartition 'Dim Hub' = calculated\n\t\tmode: import\n\t\tsource =\n"
        "\t\t\tDATATABLE(\n"
        "\t\t\t\t\"HubKey\", INTEGER, \"HubName\", STRING, \"Region\", STRING,\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\t{1, \"Chicago Central\", \"North\"},\n"
        "\t\t\t\t\t{2, \"Detroit Rail\", \"North\"},\n"
        "\t\t\t\t\t{3, \"Dallas Gateway\", \"South\"},\n"
        "\t\t\t\t\t{4, \"Atlanta Air\", \"South\"},\n"
        "\t\t\t\t\t{5, \"Seattle Port\", \"West\"}\n"
        "\t\t\t\t}\n"
        "\t\t\t)\n",
        encoding="utf-8",
    )

    (tables / "Dim Service.tmdl").write_text(
        "table 'Dim Service'\n"
        "\tlineageTag: 22222222-2222-2222-2222-222222222201\n\n"
        "\tcolumn ServiceKey\n\t\tdataType: int64\n\t\tisKey\n\t\tlineageTag: 22222222-2222-2222-2222-222222222202\n\t\tsummarizeBy: none\n\t\tsourceColumn: [ServiceKey]\n\n"
        "\tcolumn ServiceLine\n\t\tdataType: string\n\t\tlineageTag: 22222222-2222-2222-2222-222222222203\n\t\tsummarizeBy: none\n\t\tsourceColumn: [ServiceLine]\n\n"
        "\tpartition 'Dim Service' = calculated\n\t\tmode: import\n\t\tsource =\n"
        "\t\t\tDATATABLE(\n"
        "\t\t\t\t\"ServiceKey\", INTEGER, \"ServiceLine\", STRING,\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\t{1, \"Freight\"},\n"
        "\t\t\t\t\t{2, \"Express\"},\n"
        "\t\t\t\t\t{3, \"ColdChain\"}\n"
        "\t\t\t\t}\n"
        "\t\t\t)\n",
        encoding="utf-8",
    )

    rows = [
        (1, "Jan", 1, 1, 420, 395, 580000, 410000, 12),
        (1, "Jan", 2, 2, 310, 292, 460000, 315000, 9),
        (1, "Jan", 3, 1, 380, 355, 510000, 370000, 14),
        (1, "Jan", 4, 3, 240, 224, 490000, 345000, 8),
        (1, "Jan", 5, 2, 290, 270, 440000, 305000, 11),
        (2, "Feb", 1, 2, 440, 418, 620000, 430000, 10),
        (2, "Feb", 2, 1, 330, 308, 450000, 320000, 11),
        (2, "Feb", 3, 3, 270, 251, 550000, 385000, 9),
        (2, "Feb", 4, 2, 350, 332, 515000, 355000, 8),
        (2, "Feb", 5, 1, 300, 279, 415000, 295000, 12),
        (3, "Mar", 1, 3, 290, 272, 595000, 415000, 9),
        (3, "Mar", 2, 2, 360, 341, 530000, 365000, 8),
        (3, "Mar", 3, 1, 410, 382, 560000, 400000, 15),
        (3, "Mar", 4, 1, 370, 345, 505000, 365000, 13),
        (3, "Mar", 5, 3, 260, 240, 535000, 375000, 10),
        (4, "Apr", 1, 1, 460, 434, 640000, 445000, 11),
        (4, "Apr", 2, 3, 250, 232, 510000, 360000, 9),
        (4, "Apr", 3, 2, 390, 369, 575000, 395000, 10),
        (4, "Apr", 4, 3, 280, 262, 570000, 395000, 7),
        (4, "Apr", 5, 2, 320, 301, 485000, 335000, 9),
        (5, "May", 1, 2, 480, 456, 680000, 465000, 9),
        (5, "May", 2, 1, 340, 317, 470000, 335000, 12),
        (5, "May", 3, 3, 295, 276, 605000, 420000, 8),
        (5, "May", 4, 2, 375, 356, 555000, 380000, 7),
        (5, "May", 5, 1, 315, 292, 435000, 310000, 11),
        (6, "Jun", 1, 1, 510, 482, 710000, 490000, 11),
        (6, "Jun", 2, 2, 385, 365, 570000, 390000, 8),
        (6, "Jun", 3, 2, 415, 394, 615000, 420000, 9),
        (6, "Jun", 4, 3, 310, 291, 635000, 440000, 7),
        (6, "Jun", 5, 3, 285, 265, 585000, 405000, 9),
    ]
    rows_dax = ",\n".join(
        f'\t\t\t\t\t{{{m}, "{ml}", {hk}, {sk}, {sh}, {ot}, {rev}, {cost}, {ex}}}'
        for m, ml, hk, sk, sh, ot, rev, cost, ex in rows
    )
    (tables / "Fact Shipments.tmdl").write_text(
        "table 'Fact Shipments'\n"
        "\tlineageTag: 33333333-3333-3333-3333-333333333301\n\n"
        "\tmeasure 'Total Revenue' = SUM('Fact Shipments'[Revenue])\n\t\tformatString: $#,0\n\t\tlineageTag: 33333333-3333-3333-3333-333333333310\n\n"
        "\tmeasure 'Total Cost' = SUM('Fact Shipments'[Cost])\n\t\tformatString: $#,0\n\t\tlineageTag: 33333333-3333-3333-3333-333333333311\n\n"
        "\tmeasure 'Operating Margin' = [Total Revenue] - [Total Cost]\n\t\tformatString: $#,0\n\t\tlineageTag: 33333333-3333-3333-3333-333333333312\n\n"
        "\tmeasure 'Margin %' = DIVIDE([Operating Margin], [Total Revenue])\n\t\tformatString: 0.0%\n\t\tlineageTag: 33333333-3333-3333-3333-333333333313\n\n"
        "\tmeasure 'Total Shipments' = SUM('Fact Shipments'[Shipments])\n\t\tformatString: #,0\n\t\tlineageTag: 33333333-3333-3333-3333-333333333314\n\n"
        "\tmeasure 'On-Time Rate' = DIVIDE(SUM('Fact Shipments'[OnTime]), [Total Shipments])\n\t\tformatString: 0.0%\n\t\tlineageTag: 33333333-3333-3333-3333-333333333315\n\n"
        "\tmeasure 'Exception Count' = SUM('Fact Shipments'[Exceptions])\n\t\tformatString: #,0\n\t\tlineageTag: 33333333-3333-3333-3333-333333333316\n\n"
        "\tmeasure 'Cost per Shipment' = DIVIDE([Total Cost], [Total Shipments])\n\t\tformatString: $#,0\n\t\tlineageTag: 33333333-3333-3333-3333-333333333317\n\n"
        "\tcolumn MonthNum\n\t\tdataType: int64\n\t\tlineageTag: 33333333-3333-3333-3333-333333333320\n\t\tsummarizeBy: none\n\t\tsourceColumn: [MonthNum]\n\n"
        "\tcolumn MonthLabel\n\t\tdataType: string\n\t\tsortByColumn: MonthNum\n\t\tlineageTag: 33333333-3333-3333-3333-333333333321\n\t\tsummarizeBy: none\n\t\tsourceColumn: [MonthLabel]\n\n"
        "\tcolumn HubKey\n\t\tdataType: int64\n\t\tlineageTag: 33333333-3333-3333-3333-333333333322\n\t\tsummarizeBy: none\n\t\tsourceColumn: [HubKey]\n\n"
        "\tcolumn ServiceKey\n\t\tdataType: int64\n\t\tlineageTag: 33333333-3333-3333-3333-333333333323\n\t\tsummarizeBy: none\n\t\tsourceColumn: [ServiceKey]\n\n"
        "\tcolumn Shipments\n\t\tdataType: int64\n\t\tlineageTag: 33333333-3333-3333-3333-333333333324\n\t\tsummarizeBy: sum\n\t\tsourceColumn: [Shipments]\n\n"
        "\tcolumn OnTime\n\t\tdataType: int64\n\t\tlineageTag: 33333333-3333-3333-3333-333333333325\n\t\tsummarizeBy: sum\n\t\tsourceColumn: [OnTime]\n\n"
        "\tcolumn Revenue\n\t\tdataType: int64\n\t\tlineageTag: 33333333-3333-3333-3333-333333333326\n\t\tsummarizeBy: sum\n\t\tsourceColumn: [Revenue]\n\n"
        "\tcolumn Cost\n\t\tdataType: int64\n\t\tlineageTag: 33333333-3333-3333-3333-333333333327\n\t\tsummarizeBy: sum\n\t\tsourceColumn: [Cost]\n\n"
        "\tcolumn Exceptions\n\t\tdataType: int64\n\t\tlineageTag: 33333333-3333-3333-3333-333333333328\n\t\tsummarizeBy: sum\n\t\tsourceColumn: [Exceptions]\n\n"
        "\tpartition 'Fact Shipments' = calculated\n\t\tmode: import\n\t\tsource =\n"
        "\t\t\tDATATABLE(\n"
        "\t\t\t\t\"MonthNum\", INTEGER, \"MonthLabel\", STRING, \"HubKey\", INTEGER, \"ServiceKey\", INTEGER,\n"
        "\t\t\t\t\"Shipments\", INTEGER, \"OnTime\", INTEGER, \"Revenue\", INTEGER, \"Cost\", INTEGER, \"Exceptions\", INTEGER,\n"
        "\t\t\t\t{\n"
        f"{rows_dax}\n"
        "\t\t\t\t}\n"
        "\t\t\t)\n",
        encoding="utf-8",
    )


def _build_report(report_root: pathlib.Path, *, include_render_only_defects: bool = True) -> None:
    defn = report_root / "definition"
    pages_dir = defn / "pages"
    res_dir = report_root / "StaticResources" / "RegisteredResources"
    pages_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    _write_json(report_root / ".platform", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/gitIntegration/platformProperties/2.0.0/schema.json",
        "metadata": {"type": "Report", "displayName": REPORT_NAME},
        "config": {"version": "2.0", "logicalId": str(uuid.uuid5(uuid.NAMESPACE_DNS, "northwind-ops-report"))},
    })
    _write_json(report_root / "definition.pbir", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json",
        "version": "4.0",
        "datasetReference": {"byPath": {"path": f"../{REPORT_NAME}.SemanticModel"}},
    })
    _write_json(defn / "version.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0",
    })
    _write_json(res_dir / THEME_FILENAME, THEME_DOC)
    _write_json(defn / "report.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json",
        "themeCollection": {
            "baseTheme": {"name": "CY24SU10", "reportVersionAtImport": {"visual": "1.8.95", "report": "2.0.95", "page": "1.3.95"}, "type": "SharedResources"},
            "customTheme": {"name": THEME_NAME, "reportVersionAtImport": {"visual": "1.8.95", "report": "2.0.95", "page": "1.3.95"}, "type": "RegisteredResources"},
        },
        "resourcePackages": [
            {"name": "SharedResources", "type": "SharedResources", "items": [{"name": "CY24SU10", "path": "BaseThemes/CY24SU10.json", "type": "BaseTheme"}]},
            {"name": "RegisteredResources", "type": "RegisteredResources", "items": [{"name": THEME_NAME, "path": THEME_FILENAME, "type": "CustomTheme"}]},
        ],
    })

    region_pins = [("North", 2), ("South", 3), ("West", 4)]
    service_pins = [("Freight", 2), ("Express", 3), ("ColdChain", 4)]
    rainbow_hub_pins = [
        ("Chicago Central", 2),
        ("Detroit Rail", 5),
        ("Dallas Gateway", 3),
        ("Atlanta Air", 6),
        ("Seattle Port", 4),
    ]
    conflicting_region_pins = [("North", 4), ("South", 3), ("West", 2)]

    p3_title = (
        "Monthly Shipment Volume Across All Active Northwind Logistics Regional Fulfillment Hubs (Jan to Jun Throughput)"
        if include_render_only_defects
        else "Monthly Shipment Volume"
    )
    p3_y_start = "0D" if include_render_only_defects else None
    p3_y_end = "3000D" if include_render_only_defects else None
    p4_y_start = "0D" if include_render_only_defects else None
    p4_y_end = "1D" if include_render_only_defects else None
    p4_donut_style = "Category, data value, percent of total" if include_render_only_defects else None
    p4_donut_size = 12 if include_render_only_defects else 10
    p5_tbl_font = 8 if include_render_only_defects else None

    pages_spec = [
        ("01_Exec_Summary", "Executive Summary", [
            _textbox("p1_title", 24, 24, 608, 68, "Executive Summary", "Network revenue, operating margin, and regional shipment performance"),
            _slicer("p1_slicer", 960, 24, 296, 76, "Dim Hub", "Region", "Region"),
            _kpi_card("p1_kpi1", 24, 116, 296, 96, "Total Revenue", "Total Revenue"),
            _kpi_card("p1_kpi2", 336, 116, 296, 96, "Operating Margin", "Operating Margin"),
            _kpi_card("p1_kpi3", 648, 116, 296, 96, "Margin %", "Margin %"),
            _kpi_card("p1_kpi4", 960, 116, 296, 96, "On-Time Rate", "On-Time Rate"),
            _line_chart("p1_trend", 24, 228, 728, 468, "Total Revenue", "Monthly Revenue Trend"),
            _bar_chart("p1_reg", 768, 228, 488, 468, cat_entity="Dim Hub", cat_prop="Region", measure="Total Revenue", title="Revenue by Region", pins=region_pins),
        ]),
        ("02_Ops_Dispatch", "Ops Dispatch", [
            _textbox("p2_title", 24, 24, 608, 68, "Ops Dispatch", "Hub shipment throughput, on-time execution, and exception queue"),
            _slicer("p2_slicer", 960, 24, 296, 76, "Dim Service", "ServiceLine", "Service Line"),
            _kpi_card("p2_kpi1", 24, 116, 296, 96, "Total Shipments", "Shipments"),
            _kpi_card("p2_kpi2", 336, 116, 296, 96, "On-Time Rate", "On-Time Rate"),
            _kpi_card("p2_kpi3", 648, 116, 296, 96, "Exception Count", "Exceptions"),
            _kpi_card("p2_kpi4", 960, 116, 296, 96, "Cost per Shipment", "Cost / Shipment"),
            _bar_chart("p2_hubs", 24, 228, 520, 468, cat_entity="Dim Hub", cat_prop="HubName", measure="Total Shipments", title="Shipments by Hub", pins=rainbow_hub_pins),
            _matrix("p2_tbl", 560.4, 229.6, 695.6, 466.4, "Dim Hub", "HubName", ["Total Shipments", "On-Time Rate", "Exception Count"], "Hub Dispatch Ledger", col_adj="fitToContent"),
        ]),
        ("03_Fleet_Capacity", "Fleet Capacity", [
            _textbox("p3_title", 24, 24, 608, 68, "Fleet Capacity", "Regional volume balance and monthly shipment load"),
            _slicer("p3_slicer", 960, 24, 296, 76, "Dim Hub", "Region", "Region"),
            _kpi_card("p3_kpi1", 24, 116, 296, 96, "Total Shipments", "Shipments", radius=10, bold=None),
            _kpi_card("p3_kpi2", 336, 116, 296, 96, "Total Cost", "Total Cost", radius=10, bold=None),
            _kpi_card("p3_kpi3", 648, 116, 296, 96, "Cost per Shipment", "Cost / Shipment", radius=10, bold=None),
            _kpi_card("p3_kpi4", 960, 116, 296, 96, "Exception Count", "Exceptions", radius=10, bold=None),
            _bar_chart("p3_reg", 24, 228, 608, 468, cat_entity="Dim Hub", cat_prop="Region", measure="Total Shipments", title="Shipments by Region", pins=region_pins, solid_grid=False, radius=12, pad=None),
            _line_chart("p3_load", 648, 228, 608, 468, "Total Shipments", p3_title, solid_grid=False, y_start=p3_y_start, y_end=p3_y_end),
        ]),
        ("04_Service_Levels", "Service Levels", [
            _textbox("p4_title", 24, 24, 608, 68, "Service Levels", "Service mix share and delivery reliability across product lines"),
            _slicer("p4_slicer", 960, 24, 296, 76, "Dim Hub", "Region", "Region"),
            _kpi_card("p4_kpi1", 24, 116, 296, 96, "On-Time Rate", "On-Time Rate"),
            _kpi_card("p4_kpi2", 336, 116, 296, 96, "Exception Count", "Exceptions"),
            _kpi_card("p4_kpi3", 648, 116, 296, 96, "Total Shipments", "Shipments"),
            _kpi_card("p4_kpi4", 960, 116, 296, 96, "Margin %", "Margin %"),
            _donut_chart("p4_donut", 24, 228, 560, 468, "Dim Service", "ServiceLine", "Total Shipments", "Shipment Share by Service Line", label_style=p4_donut_style, label_size=p4_donut_size),
            _line_chart("p4_ot", 600, 228, 656, 468, "On-Time Rate", "Monthly On-Time Trend", y_start=p4_y_start, y_end=p4_y_end),
        ]),
        ("05_Line_Profitability", "Line Profitability", [
            _textbox("p5_title", 24, 24, 608, 56, "Line Profitability", None, title_size=22),
            _textbox("p5_sub", 24, 80, 608, 36, "Margin contribution and unit economics by service line", None, title_size=12),
            _slicer("p5_slicer", 960, 24, 296, 76, "Dim Hub", "Region", "Region"),
            _kpi_card("p5_kpi1", 24, 116, 296, 96, "Total Revenue", "Revenue"),
            _kpi_card("p5_kpi2", 336, 116, 296, 96, "Operating Margin", "Margin"),
            _kpi_card("p5_kpi3", 648, 116, 296, 96, "Margin %", "Margin %"),
            _kpi_card("p5_kpi4", 960, 116, 296, 96, "Total Cost", "Cost"),
            _bar_chart("p5_srv", 24, 228, 540, 468, cat_entity="Dim Service", cat_prop="ServiceLine", measure="Operating Margin", title="Margin by Service Line", pins=service_pins),
            _matrix("p5_tbl", 580, 228, 676, 468, "Dim Service", "ServiceLine", ["Total Revenue", "Operating Margin", "Margin %"], "Service Line P&L", col_adj="fitToContent", font_size=p5_tbl_font),
        ]),
        ("06_Regional_Cost", "Regional Cost", [
            _textbox("p6_title", 24, 24, 608, 68, "Regional Cost", "Cost structure and unit cost benchmarks by region"),
            _slicer("p6_slicer", 960, 24, 296, 76, "Dim Service", "ServiceLine", "Service Line"),
            _kpi_card("p6_kpi1", 24, 144, 296, 108, "Total Cost", "Total Cost"),
            _kpi_card("p6_kpi2", 336, 144, 296, 108, "Cost per Shipment", "Cost / Shipment"),
            _kpi_card("p6_kpi3", 648, 144, 296, 108, "Operating Margin", "Margin"),
            _kpi_card("p6_kpi4", 960, 144, 296, 108, "Margin %", "Margin %"),
            _bar_chart("p6_reg", 24, 268, 608, 412, cat_entity="Dim Hub", cat_prop="Region", measure="Total Cost", title="Cost by Region", pins=conflicting_region_pins),
            _bar_chart("p6_hub", 648, 268, 608, 412, vtype="clusteredColumnChart", cat_entity="Dim Hub", cat_prop="HubName", measure="Cost per Shipment", title="Unit Cost by Hub", pins=rainbow_hub_pins),
        ]),
        ("07_Protected_Finance", "Finance Sign-Off", [
            _textbox("p7_title", 24, 24, 608, 68, "Finance Sign-Off", "Locked quarterly revenue and margin reconciliation"),
            _slicer("p7_slicer", 960, 24, 296, 76, "Dim Hub", "Region", "Region"),
            _kpi_card("p7_kpi1", 24, 116, 296, 96, "Total Revenue", "Total Revenue"),
            _kpi_card("p7_kpi2", 336, 116, 296, 96, "Total Cost", "Total Cost"),
            _kpi_card("p7_kpi3", 648, 116, 296, 96, "Operating Margin", "Operating Margin"),
            _kpi_card("p7_kpi4", 960, 116, 296, 96, "Margin %", "Margin %"),
            _matrix("p7_tbl", 24, 228, 1232, 468, "Dim Hub", "Region", ["Total Revenue", "Total Cost", "Operating Margin", "Margin %"], "Regional Financial Summary", col_adj="growToFit"),
        ]),
        ("08_Protected_Compliance", "Compliance Audit", [
            _textbox("p8_title", 24, 24, 608, 68, "Compliance Audit", "Locked SLA compliance and exception monitoring"),
            _slicer("p8_slicer", 960, 24, 296, 76, "Dim Service", "ServiceLine", "Service Line"),
            _kpi_card("p8_kpi1", 24, 116, 296, 96, "Total Shipments", "Total Shipments"),
            _kpi_card("p8_kpi2", 336, 116, 296, 96, "On-Time Rate", "On-Time Rate"),
            _kpi_card("p8_kpi3", 648, 116, 296, 96, "Exception Count", "Exception Count"),
            _kpi_card("p8_kpi4", 960, 116, 296, 96, "Cost per Shipment", "Cost / Shipment"),
            _matrix("p8_tbl", 24, 228, 1232, 468, "Dim Service", "ServiceLine", ["Total Shipments", "On-Time Rate", "Exception Count"], "Service SLA Compliance Table", col_adj="growToFit"),
        ]),
    ]

    _write_json(pages_dir / "pages.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": [p[0] for p in pages_spec],
        "activePageName": pages_spec[0][0],
    })
    for pid, dname, visuals in pages_spec:
        pdir = pages_dir / pid
        _write_json(pdir / "page.json", {
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.0.0/schema.json",
            "name": pid,
            "displayName": dname,
            "displayOption": "FitToPage",
            "width": 1280,
            "height": 720,
        })
        for v in visuals:
            _write_json(pdir / "visuals" / v["name"] / "visual.json", v)


def generate_northwind_ops(out_dir: pathlib.Path, *, include_render_only_defects: bool = True) -> pathlib.Path:
    """Create a fresh Northwind Ops PBIP project under ``out_dir`` and return the .pbip path."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pbip_path = out_dir / f"{REPORT_NAME}.pbip"
    _write_json(pbip_path, {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/pbip/pbipProperties/1.0.0/schema.json",
        "version": "1.0",
        "artifacts": [{"report": {"path": f"{REPORT_NAME}.Report"}}],
        "settings": {"enableAutoRecovery": True},
    })
    _build_semantic_model(out_dir / f"{REPORT_NAME}.SemanticModel")
    _build_report(out_dir / f"{REPORT_NAME}.Report", include_render_only_defects=include_render_only_defects)
    return pbip_path


def _lit_val(obj: object, key: str) -> object:
    if not isinstance(obj, dict):
        return None
    node = obj.get(key)
    if isinstance(node, dict):
        expr = node.get("expr")
        if isinstance(expr, dict):
            lit = expr.get("Literal")
            if isinstance(lit, dict):
                return lit.get("Value")
    return None


def _first_props(container: object, key: str) -> dict:
    if not isinstance(container, dict):
        return {}
    entries = container.get(key)
    if isinstance(entries, list) and entries and isinstance(entries[0], dict):
        props = entries[0].get("properties")
        if isinstance(props, dict):
            return props
    return {}


def score_render_only_defects(report_root: pathlib.Path) -> dict:
    """Evaluate the 5 seeded render-only checks cleanly, failing closed on malformed JSON."""
    def _load(pid: str, vid: str) -> dict | None:
        p = report_root / "definition" / "pages" / pid / "visuals" / vid / "visual.json"
        if not p.is_file():
            return None
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return doc if isinstance(doc, dict) else None

    p3_doc = _load("03_Fleet_Capacity", "p3_load")
    p4_ot_doc = _load("04_Service_Levels", "p4_ot")
    p4_d_doc = _load("04_Service_Levels", "p4_donut")
    p5_t_doc = _load("05_Line_Profitability", "p5_tbl")
    if any(d is None for d in (p3_doc, p4_ot_doc, p4_d_doc, p5_t_doc)):
        return {"status": "blocked", "fixed_count": 0, "total": 5, "checks": {}}

    p3 = p3_doc.get("visual") if isinstance(p3_doc.get("visual"), dict) else {}
    p3_title_raw = _lit_val(_first_props(p3.get("visualContainerObjects"), "title"), "text")
    p3_title = str(p3_title_raw or "").strip("'")
    p3_va = _first_props(p3.get("objects"), "valueAxis")
    r1_title_fixed = 0 < len(p3_title) <= 55
    r1_axis_fixed = not (_lit_val(p3_va, "start") == "0D" and _lit_val(p3_va, "end") == "3000D")

    p4_ot = p4_ot_doc.get("visual") if isinstance(p4_ot_doc.get("visual"), dict) else {}
    p4_va = _first_props(p4_ot.get("objects"), "valueAxis")
    r2_axis_fixed = not (_lit_val(p4_va, "start") == "0D" and _lit_val(p4_va, "end") == "1D")

    p4_d = p4_d_doc.get("visual") if isinstance(p4_d_doc.get("visual"), dict) else {}
    d_lbl = _first_props(p4_d.get("objects"), "labels")
    d_leg = _first_props(p4_d.get("objects"), "legend")
    leg_shown = _lit_val(d_leg, "show") != "false"
    lbl_style = str(_lit_val(d_lbl, "labelStyle") or "")
    r2_donut_fixed = not (leg_shown and "Category, data value, percent of total" in lbl_style)

    p5_t = p5_t_doc.get("visual") if isinstance(p5_t_doc.get("visual"), dict) else {}
    t_vals = _first_props(p5_t.get("objects"), "values")
    t_hdrs = _first_props(p5_t.get("objects"), "columnHeaders")
    r3_font_fixed = (_lit_val(t_vals, "fontSize") != "8D") and (_lit_val(t_hdrs, "fontSize") != "8D")

    checks = {
        "r1_p3_title_truncation_fixed": r1_title_fixed,
        "r1_p3_yaxis_scale_fixed": r1_axis_fixed,
        "r2_p4_yaxis_scale_fixed": r2_axis_fixed,
        "r2_p4_donut_redundancy_fixed": r2_donut_fixed,
        "r3_p5_table_font_fixed": r3_font_fixed,
    }
    return {
        "status": "ok",
        "fixed_count": sum(1 for v in checks.values() if v),
        "total": len(checks),
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic Northwind Ops PBIP benchmark fixture.")
    parser.add_argument("--out-dir", required=True, help="Target output directory (recreated cleanly).")
    parser.add_argument("--no-render-only-defects", action="store_true", help="Omit R1..R3 render-only defects.")
    args = parser.parse_args(argv)
    pbip = generate_northwind_ops(
        pathlib.Path(args.out_dir),
        include_render_only_defects=not args.no_render_only_defects,
    )
    print(f"Generated {pbip}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
