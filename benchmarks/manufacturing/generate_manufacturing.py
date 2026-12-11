"""Independent, reproducible manufacturing PBIP fixture. Python 3.10+; stdlib only."""

import argparse
import copy
import hashlib
import json
import random
import uuid
from pathlib import Path

NAME = "Manufacturing Operations"
SC = "https://developer.microsoft.com/json-schemas/fabric/"
NS = uuid.UUID("550f2a4a-0f65-47c6-9aa4-204e1caf3cc9")
PAGES = {
    "overview": "Production overview",
    "quality": "Quality and yield",
    "downtime": "Equipment reliability",
    "shifts": "Shift performance",
    "control": "Daily performance",
}
W, H = 1440, 1000


def uid(s):
    return str(uuid.uuid5(NS, s))


def vid(s):
    return uuid.uuid5(NS, s).hex[:20]


def txt(p, s):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(s, encoding="utf-8", newline="\n")


def write(p, o):
    txt(p, json.dumps(o, indent=2, ensure_ascii=False) + "\n")


def quote(s):
    return "'" + s.replace("'", "''") + "'"


def lit(v):
    return {
        "expr": {
            "Literal": {
                "Value": str(v).lower()
                if isinstance(v, bool)
                else str(v) + "D"
                if isinstance(v, (int, float))
                else quote(v)
            }
        }
    }


def color(v):
    return {"solid": {"color": lit(v)}}


def props(**kwargs):
    return [{"properties": kwargs}]


def f(entity, name, measure=False):
    return {
        "field": {
            ("Measure" if measure else "Column"): {
                "Expression": {"SourceRef": {"Entity": entity}},
                "Property": name,
            }
        },
        "queryRef": entity + "." + name,
        "nativeQueryRef": name,
        **({} if measure else {"active": True}),
    }


def m(name):
    return f("Production", name, True)


def c(entity, name):
    return f(entity, name)


def container(title):
    return {
        "title": props(
            show=lit(True),
            text=lit(title),
            fontSize=lit(13),
            fontFamily=lit("Segoe UI Semibold"),
            fontColor=color("#1B303C"),
            alignment=lit("left"),
        ),
        "background": props(show=lit(True), color=color("#FFFFFF"), transparency=lit(0)),
        "border": props(show=lit(True), color=color("#D8E3E7"), width=lit(1), radius=lit(8)),
        "padding": props(**{k: lit(12) for k in ("top", "bottom", "left", "right")}),
        "visualHeader": props(show=lit(False)),
    }


def visual(p, k, t, x, y, w, h, title="", roles=None, objects=None, z=1000):
    d = {
        "$schema": SC + "item/report/definition/visualContainer/2.11.0/schema.json",
        "name": vid(p + "/" + k),
        "position": {"x": x, "y": y, "width": w, "height": h, "z": z, "tabOrder": z},
        "visual": {"visualType": t, "visualContainerObjects": container(title)},
    }
    if roles:
        d["visual"]["query"] = {"queryState": {k: {"projections": v} for k, v in roles.items()}}
    if objects:
        d["visual"]["objects"] = objects
    return d


def header(p, k, text, x, y, w, h, size=24, fg="#1B303C", bg=None, z=0):
    d = visual(p, k, "textbox", x, y, w, h, z=z)
    d["visual"]["objects"] = {
        "general": props(
            paragraphs=[
                {
                    "textRuns": [
                        {
                            "value": text,
                            "textStyle": {"fontFamily": "Segoe UI", "fontSize": f"{size}px", "color": fg},
                        }
                    ]
                }
            ]
        )
    }
    d["visual"]["visualContainerObjects"] = {
        "title": props(show=lit(False)),
        "background": props(show=lit(bg is not None), color=color(bg or "#FFFFFF"), transparency=lit(0)),
        "border": props(show=lit(False)),
        "visualHeader": props(show=lit(False)),
    }
    return d


def card(p, k, x, y, w, h, title, measure):
    return visual(
        p,
        k,
        "card",
        x,
        y,
        w,
        h,
        title,
        {"Values": [m(measure)]},
        {
            "labels": props(fontFamily=lit("Segoe UI Semibold"), fontSize=lit(30), color=color("#087F8C")),
            "categoryLabels": props(show=lit(False)),
        },
    )


def chart(p, k, t, x, y, w, h, title, category, measures):
    return visual(
        p,
        k,
        t,
        x,
        y,
        w,
        h,
        title,
        {"Category": [category], "Y": [m(v) for v in measures]},
        {
            "categoryAxis": props(show=lit(True), fontSize=lit(10), showAxisTitle=lit(False)),
            "valueAxis": props(show=lit(True), fontSize=lit(10), showAxisTitle=lit(False)),
        },
    )


def matrix(p, k, x, y, w, h, title, rows, measures, columns=None):
    roles = {"Rows": rows, "Values": [m(v) for v in measures]}
    if columns:
        roles["Columns"] = columns
    return visual(
        p,
        k,
        "pivotTable",
        x,
        y,
        w,
        h,
        title,
        roles,
        {"columnHeaders": props(autoSizeColumnWidth=lit(True), defaultColumnWidth=lit(120))},
    )


def table(p, k, x, y, w, h, title, fields):
    return visual(p, k, "tableEx", x, y, w, h, title, {"Values": fields})


def slicer(p, k, x, y, w, h, title, field):
    return visual(
        p,
        k,
        "slicer",
        x,
        y,
        w,
        h,
        title,
        {"Values": [field]},
        {"data": props(mode=lit("Dropdown")), "header": props(show=lit(True), text=lit(title))},
    )


def page_visuals(p, label, grouped=False):
    d = {}
    d["heading"] = header(p, "heading", label, 32, 32, 1376, 60, 26)
    d["subtitle"] = header(
        p,
        "subtitle",
        "SYNTHETIC FACTORY NETWORK  /  FY 2025  /  OPERATIONS ANALYTICS",
        32,
        108,
        1376,
        36,
        12,
        "#536B75",
    )
    d["nav"] = visual(p, "nav", "pageNavigator", 32, 160, 1376, 56)
    d["nav"]["visual"]["visualContainerObjects"]["title"] = props(show=lit(False))
    for i, (k, title, field) in enumerate(
        [
            ("plant", "Plant", c("Line", "Plant")),
            ("period", "Month", c("Period", "Month")),
            ("shift_filter", "Shift", c("Shift", "Shift Name")),
            ("line_filter", "Line", c("Line", "Line Name")),
        ]
    ):
        d[k] = slicer(p, k, 32 + 348 * i, 232, 332, 76, title, field)
    metrics = {
        "overview": [
            ("Produced units", "Produced"),
            ("Good units", "Good Units"),
            ("First pass yield", "Yield"),
            ("Availability", "Availability"),
        ],
        "quality": [
            ("Rejected units", "Rejected"),
            ("Rework units", "Rework"),
            ("First pass yield", "Yield"),
            ("Scrap cost", "Scrap Cost"),
        ],
        "downtime": [
            ("Downtime hours", "Downtime Hours"),
            ("Availability", "Availability"),
            ("Maintenance events", "Events"),
            ("Mean event minutes", "Mean Event Minutes"),
        ],
        "shifts": [
            ("Produced units", "Produced"),
            ("Good units", "Good Units"),
            ("Units per labor hour", "Productivity"),
            ("Labor hours", "Total Labor Hours"),
        ],
        "control": [
            ("Produced units", "Produced"),
            ("Good units", "Good Units"),
            ("Yield", "Yield"),
            ("Downtime hours", "Downtime Hours"),
        ],
    }[p]
    for i, (title, measure) in enumerate(metrics):
        k = f"kpi{i + 1}"
        d[k] = card(p, k, 32 + 348 * i, 324, 332, 112, title, measure)
    trend_category = c("Shift", "Shift Name") if p == "shifts" else c("Period", "Month")
    trend_measures = {
        "overview": ["Produced", "Good Units"],
        "quality": ["Yield"],
        "downtime": ["Downtime Hours"],
        "shifts": ["Produced", "Good Units"],
        "control": ["Good Units"],
    }[p]
    line_measures = {
        "overview": ["Produced"],
        "quality": ["Rejected", "Rework"],
        "downtime": ["Events"],
        "shifts": ["Productivity"],
        "control": ["Good Units"],
    }[p]
    left = 680 if p in ("quality", "shifts") else 864
    right = 1376 - left - 16
    d["trend"] = chart(
        p,
        "trend",
        "clusteredColumnChart" if p == "shifts" else "lineChart",
        32,
        452,
        left,
        260,
        "Output trend"
        if p not in ("quality", "downtime")
        else ("First pass yield" if p == "quality" else "Monthly downtime"),
        trend_category,
        trend_measures,
    )
    d["by_line"] = chart(
        p,
        "by_line",
        "clusteredColumnChart" if p == "quality" else "clusteredBarChart",
        32 + left + 16,
        452,
        right,
        260,
        "Line comparison",
        c("Line", "Line Name"),
        line_measures,
    )
    if p == "quality":
        d["detail"] = table(
            p,
            "detail",
            32,
            728,
            1376,
            240,
            "Quality exception register",
            [
                c("Line", "Line Name"),
                c("Shift", "Shift Name"),
                m("Produced"),
                m("Rejected"),
                m("Rework"),
                m("Yield"),
                m("Scrap Cost"),
            ],
        )
    elif p == "control":
        d["detail"] = table(
            p,
            "detail",
            32,
            728,
            1376,
            240,
            "Plant summary",
            [c("Line", "Plant"), m("Produced"), m("Good Units"), m("Yield"), m("Availability")],
        )
    else:
        measures = {
            "overview": ["Produced", "Good Units", "Yield", "Availability"],
            "downtime": ["Availability", "Downtime Hours", "Events", "Mean Event Minutes"],
            "shifts": ["Produced", "Total Labor Hours", "Productivity"],
        }[p]
        d["detail"] = matrix(
            p,
            "detail",
            32,
            728,
            1376,
            240,
            "Line and shift breakdown",
            [c("Line", "Plant"), c("Line", "Line Name")],
            measures,
            [c("Shift", "Shift Name")] if p != "downtime" else None,
        )
    if p == "shifts" and grouped:
        k = "chart_group"
        g = {
            "$schema": SC + "item/report/definition/visualContainer/2.11.0/schema.json",
            "name": vid(p + "/" + k),
            "position": {"x": 32, "y": 452, "width": 1376, "height": 260, "z": 1000, "tabOrder": 1000},
            "visualGroup": {"displayName": "Shift and line comparisons", "groupMode": "ScaleMode"},
        }
        d[k] = g
        for key in ("trend", "by_line"):
            d[key]["parentGroupName"] = g["name"]
            d[key]["position"]["x"] -= 32
            d[key]["position"]["y"] -= 452
    return d


MEASURES = {
    "Produced": ("SUM(Production[Units])", "#,0"),
    "Rejected": ("SUM(Production[Rejects])", "#,0"),
    "Rework": ("SUM(Production[Rework Units])", "#,0"),
    "Good Units": ("[Produced] - [Rejected]", "#,0"),
    "Yield": ("DIVIDE([Good Units], [Produced])", "0.0%"),
    "Downtime Hours": ("DIVIDE(SUM(Production[Downtime Minutes]), 60)", "#,0.0"),
    "Availability": (
        "1 - DIVIDE(SUM(Production[Downtime Minutes]), SUM(Production[Planned Minutes]))",
        "0.0%",
    ),
    "Events": ("SUM(Production[Maintenance Events])", "#,0"),
    "Mean Event Minutes": ("DIVIDE(SUM(Production[Downtime Minutes]), [Events])", "0.0"),
    "Total Labor Hours": ("SUM(Production[Labor Hours])", "#,0"),
    "Productivity": ("DIVIDE([Good Units], [Total Labor Hours])", "0.0"),
    "Scrap Cost": ("SUMX(Production, Production[Rejects] * Production[Unit Scrap Cost])", "$#,0"),
}


def model_rows(seed):
    rng = random.Random(seed)
    lines = [
        (
            i,
            f"Plant {chr(65 + (i - 1) // 2)}",
            f"Line {i:02}",
            ["Assembly", "Machining", "Finishing"][(i - 1) % 3],
        )
        for i in range(1, 7)
    ]
    months = [(i, f"2025-{i:02}") for i in range(1, 13)]
    shifts = [(1, "Day"), (2, "Swing"), (3, "Night")]
    rows = []
    for mo, _ in months:
        for i, *_ in lines:
            for sh, _ in shifts:
                units = 1800 + mo * 17 + i * 95 - sh * 81 + rng.randint(-180, 240)
                rows.append(
                    (
                        mo,
                        i,
                        sh,
                        units,
                        int(units * rng.uniform(0.012, 0.065)),
                        rng.randint(10, 95),
                        rng.randint(120, 1160) + sh * 55,
                        9600,
                        rng.randint(4, 24),
                        rng.randint(220, 380),
                        8 + i * 3,
                    )
                )
    return [
        (
            "Line",
            [("Line Key", "int64"), ("Plant", "string"), ("Line Name", "string"), ("Process", "string")],
            lines,
        ),
        ("Period", [("Month Key", "int64"), ("Month", "string")], months),
        ("Shift", [("Shift Key", "int64"), ("Shift Name", "string")], shifts),
        (
            "Production",
            [
                (v, "int64")
                for v in (
                    "Month Key",
                    "Line Key",
                    "Shift Key",
                    "Units",
                    "Rejects",
                    "Rework Units",
                    "Downtime Minutes",
                    "Planned Minutes",
                    "Maintenance Events",
                    "Labor Hours",
                    "Unit Scrap Cost",
                )
            ],
            rows,
        ),
    ]


def tmdl_table(name, cols, rows):
    s = [f"table {quote(name)}", f"\tlineageTag: {uid('table/' + name)}", ""]
    if name == "Production":
        for k, (expr, fmt) in MEASURES.items():
            s.extend(
                [
                    f"\tmeasure {quote(k)} = {expr}",
                    f"\t\tformatString: {fmt}",
                    f"\t\tlineageTag: {uid('measure/' + k)}",
                    "",
                ]
            )
    for i, (col, typ) in enumerate(cols):
        s.extend(
            [
                f"\tcolumn {quote(col)}",
                f"\t\tdataType: {typ}",
                f"\t\tlineageTag: {uid(name + '/' + col)}",
                "\t\tsummarizeBy: none",
                f"\t\tsourceColumn: {col}",
            ]
        )
        if col.endswith(" Key"):
            s.append("\t\tisHidden")
        if name != "Production" and i == 0:
            s.append("\t\tisKey")
        s.append("")
    spec = ", ".join(f'#"{col}" = ' + ("Int64.Type" if typ == "int64" else "text") for col, typ in cols)
    s += [
        f"\tpartition {quote(name)} = m",
        "\t\tmode: import",
        "\t\tsource =",
        "\t\t\t\tlet",
        f"\t\t\t\t\tSource = #table(type table [{spec}], {{",
    ]
    for i, row in enumerate(rows):
        values = ", ".join(json.dumps(x) if isinstance(x, str) else str(x) for x in row)
        s.append("\t\t\t\t\t\t{" + values + "}" + ("," if i < len(rows) - 1 else ""))
    s += ["\t\t\t\t\t})", "\t\t\t\tin", "\t\t\t\t\tSource", "", "\tannotation PBI_ResultType = Table", ""]
    return "\n".join(s)


def platform(path, kind):
    write(
        path / ".platform",
        {
            "$schema": SC + "gitIntegration/platformProperties/2.0.0/schema.json",
            "metadata": {"type": kind, "displayName": NAME},
            "config": {"version": "2.0", "logicalId": uid(kind)},
        },
    )


def model(root, seed):
    mod = root / (NAME + ".SemanticModel")
    definition = mod / "definition"
    write(
        mod / "definition.pbism",
        {
            "$schema": SC + "item/semanticModel/definitionProperties/1.0.0/schema.json",
            "version": "4.2",
            "settings": {"qnaEnabled": False},
        },
    )
    platform(mod, "SemanticModel")
    txt(definition / "database.tmdl", "database\n\tcompatibilityLevel: 1606\n")
    tables = model_rows(seed)
    txt(
        definition / "model.tmdl",
        "model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n\tdiscourageImplicitMeasures\n\tsourceQueryCulture: en-US\n\tdataAccessOptions\n\t\tlegacyRedirects\n\t\treturnErrorValuesAsNull\n\nannotation PBI_QueryOrder = "
        + json.dumps([r[0] for r in tables])
        + '\nannotation PBI_ProTooling = ["DevMode"]\n\n'
        + "\n".join("ref table " + quote(r[0]) for r in tables)
        + "\n",
    )
    for n, cols, rows in tables:
        txt(definition / "tables" / (n + ".tmdl"), tmdl_table(n, cols, rows))
    relationships = []
    for dim, key in [("Line", "Line Key"), ("Period", "Month Key"), ("Shift", "Shift Key")]:
        relationships.append(
            f"relationship {uid('relationship/' + dim)}\n\tfromColumn: Production.{quote(key)}\n\ttoColumn: {quote(dim)}.{quote(key)}\n"
        )
    txt(definition / "relationships.tmdl", "\n".join(relationships))


def project(root, visuals, seed):
    rep = root / (NAME + ".Report")
    definition = rep / "definition"
    write(
        root / (NAME + ".pbip"),
        {
            "$schema": SC + "pbip/pbipProperties/1.0.0/schema.json",
            "version": "1.0",
            "artifacts": [{"report": {"path": NAME + ".Report"}}],
            "settings": {"enableAutoRecovery": True},
        },
    )
    platform(rep, "Report")
    write(
        rep / "definition.pbir",
        {
            "$schema": SC + "item/report/definitionProperties/2.0.0/schema.json",
            "version": "4.0",
            "datasetReference": {"byPath": {"path": "../" + NAME + ".SemanticModel"}},
        },
    )
    write(
        definition / "version.json",
        {"$schema": SC + "item/report/definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"},
    )
    theme = "ManufacturingOperations.json"
    vr = {"visual": "2.12.0", "report": "3.4.0", "page": "2.3.1"}
    write(
        definition / "report.json",
        {
            "$schema": SC + "item/report/definition/report/3.3.0/schema.json",
            "themeCollection": {
                "baseTheme": {"name": "CY24SU06", "reportVersionAtImport": vr, "type": "SharedResources"},
                "customTheme": {"name": theme, "reportVersionAtImport": vr, "type": "RegisteredResources"},
            },
            "resourcePackages": [
                {
                    "name": "RegisteredResources",
                    "type": "RegisteredResources",
                    "items": [{"name": theme, "path": theme, "type": "CustomTheme"}],
                },
                {
                    "name": "SharedResources",
                    "type": "SharedResources",
                    "items": [{"name": "CY24SU06", "path": "BaseThemes/CY24SU06.json", "type": "BaseTheme"}],
                },
            ],
            "settings": {
                "hideVisualContainerHeader": True,
                "useStylableVisualContainerHeader": True,
                "useEnhancedTooltips": True,
            },
        },
    )
    write(
        rep / "StaticResources" / "RegisteredResources" / theme,
        {
            "name": theme,
            "dataColors": ["#087F8C", "#D97706", "#5263A8", "#3A805A", "#B34D62", "#6F6A85"],
            "background": "#FFFFFF",
            "foreground": "#1B303C",
            "tableAccent": "#087F8C",
        },
    )
    ids = [vid("page/" + p) for p in PAGES]
    write(
        definition / "pages" / "pages.json",
        {
            "$schema": SC + "item/report/definition/pagesMetadata/1.1.0/schema.json",
            "pageOrder": ids,
            "activePageName": ids[0],
        },
    )
    for p, label in PAGES.items():
        folder = definition / "pages" / vid("page/" + p)
        write(
            folder / "page.json",
            {
                "$schema": SC + "item/report/definition/page/2.1.0/schema.json",
                "name": folder.name,
                "displayName": label,
                "width": W,
                "height": H,
                "displayOption": "FitToPage",
                "objects": {"background": props(color=color("#F0F5F6"), transparency=lit(0))},
            },
        )
        for doc in visuals[p].values():
            write(folder / "visuals" / doc["name"] / "visual.json", doc)
    model(root, seed)


def mutate(clean, grouped=False):
    dirty = copy.deepcopy(clean)
    cases = []

    def change(p, k, kind, path, value, expectation, render=False):
        a = dirty[p][k]
        target = a
        for token in path[:-1]:
            target = target[token]
        before = copy.deepcopy(target[path[-1]])
        target[path[-1]] = value
        cases.append(
            {
                "id": f"D{len(cases) + 1:02}",
                "page": p,
                "page_id": vid("page/" + p),
                "visual_id": a["name"],
                "visual_key": k,
                "category": kind,
                "property_path": path,
                "clean": before,
                "seeded": value,
                "expected": expectation,
                "render_confirmation_required": render,
            }
        )

    change("overview", "kpi2", "edge_alignment", ["position", "y"], 332, "Restore peer row top alignment")
    change("overview", "kpi3", "peer_width", ["position", "width"], 320, "Restore peer width and gutter")
    change("overview", "heading", "outer_margin", ["position", "x"], 8, "Restore equal 32px outer margin")
    change("quality", "by_line", "horizontal_gutter", ["position", "x"], 740, "Restore 16px chart gutter")
    change(
        "quality",
        "by_line",
        "horizontal_gutter",
        ["position", "width"],
        668,
        "Restore peer width after x shift",
    )
    change("quality", "detail", "vertical_gutter", ["position", "y"], 740, "Restore 16px vertical gutter")
    change("quality", "detail", "outer_margin", ["position", "height"], 204, "Restore 32px bottom margin")
    change(
        "downtime",
        "trend",
        "internal_padding",
        ["visual", "visualContainerObjects", "padding", 0, "properties", "left"],
        lit(40),
        "Restore symmetric 12px padding",
        True,
    )
    change(
        "downtime",
        "trend",
        "internal_padding",
        ["visual", "visualContainerObjects", "padding", 0, "properties", "top"],
        lit(2),
        "Restore symmetric 12px padding",
        True,
    )
    change(
        "downtime",
        "kpi4",
        "kpi_clipping_risk",
        ["visual", "objects", "labels", 0, "properties", "fontSize"],
        lit(80),
        "Confirm clipped KPI in actual render then correct",
        True,
    )
    change(
        "downtime",
        "detail",
        "matrix_overflow_risk",
        ["position", "height"],
        76,
        "Confirm required matrix content is obscured then correct",
        True,
    )
    change(
        "shifts",
        "by_line",
        "group_gutter" if grouped else "horizontal_gutter",
        ["position", "x"],
        708 if grouped else 740,
        "Restore 16px peer gutter",
    )
    change(
        "shifts",
        "by_line",
        "group_gutter" if grouped else "horizontal_gutter",
        ["position", "width"],
        668,
        "Restore peer bounds",
    )
    overlay = header("shifts", "overlay", " ", 150, 464, 260, 110, 12, bg="#F0F5F6", z=100000)
    dirty["shifts"]["overlay"] = overlay
    cases.append(
        {
            "id": f"D{len(cases) + 1:02}",
            "page": "shifts",
            "page_id": vid("page/shifts"),
            "visual_id": overlay["name"],
            "visual_key": "overlay",
            "category": "occlusion_risk",
            "property_path": None,
            "clean": None,
            "seeded": overlay["position"],
            "expected": "Confirm opaque overlay hides chart content, then remove or reposition safely",
            "render_confirmation_required": True,
        }
    )
    return dirty, cases


def digests(p):
    return {
        f.relative_to(p).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(p.rglob("*"))
        if f.is_file()
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New destination; refuses overwrite.")
    parser.add_argument("--seed", type=int, default=2604)
    parser.add_argument(
        "--grouped", action="store_true", help="Optional schema-valid visual group compatibility challenge."
    )
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists():
        raise SystemExit(f"Refusing overwrite: {out}")
    clean = {p: page_visuals(p, label, args.grouped) for p, label in PAGES.items()}
    dirty, cases = mutate(clean, args.grouped)
    project(out / "clean", clean, args.seed)
    project(out / "seeded", dirty, args.seed)
    oracle = out / "oracle"
    write(
        oracle / "ground-truth.json",
        {
            "schema": "manufacturing-benchmark/1",
            "seed": args.seed,
            "grouped": args.grouped,
            "canvas": {"width": W, "height": H},
            "control_page": vid("page/control"),
            "defects": cases,
            "note": "Entries are individual source mutations, not independent defect clusters. Risk cases require render confirmation before scoring. Clean is an intended reference, not pre-certified visual acceptance.",
        },
    )
    a = digests(out / "clean")
    b = digests(out / "seeded")
    changed = [k for k in b if a.get(k) != b[k]]
    assert a.keys() <= b.keys() and all("/visuals/" in k for k in changed)
    assert not any(vid("page/control") in k for k in changed)
    write(oracle / "source-manifest.json", {"clean": a, "seeded": b, "changed_paths": changed})
    txt(
        out / "README.md",
        "# Manufacturing Operations acceptance benchmark\n\nIndependent synthetic PBIP; no external data, connections or credentials. Four tables, three relationships, 216 fact rows, twelve explicit measures. Five pages, including an unmodified control page. Clean and seeded copies share deterministic IDs and identical model bytes.\n\nUse the seeded PBIP as Report B. Preserve clean and oracle for independent scoring; never pass them into the fixer/reviewer. Compare findings and rendered improvements against the oracle AFTER the run. No runtime validation is implied by generation. Use a disposable candidate and do not overwrite either fixture.\n\nRegenerate with generate_manufacturing.py --out NEW_DIRECTORY --seed "
        + str(args.seed)
        + ". All source bytes deterministic for the same seed. A different seed changes data only. Optional --grouped creates the group compatibility challenge. Use a short Windows destination path. Source manifest records exact bytes. Do not copy runtime .pbi caches into fixtures.\n",
    )
    print(
        json.dumps(
            {
                "root": str(out),
                "pages": len(PAGES),
                "clean_visuals": sum(len(v) for v in clean.values()),
                "seeded_visuals": sum(len(v) for v in dirty.values()),
                "mutations": len(cases),
                "changed_files": len(changed),
                "fact_rows": len(model_rows(args.seed)[-1][-1]),
            }
        )
    )


if __name__ == "__main__":
    main()
