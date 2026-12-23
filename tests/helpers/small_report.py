"""A small valid report project for tests."""
from __future__ import annotations

import json
from pathlib import Path


def _make_pbip(tmp_path: Path, *, pages: tuple[str, ...] = ("p1", "p2", "p3")) -> Path:
    root = tmp_path / "Sample"
    report = root / "Sample.Report"
    model = root / "Sample.SemanticModel"
    (root / "Sample.pbip").parent.mkdir(parents=True, exist_ok=True)
    (root / "Sample.pbip").write_text(json.dumps({
        "version": "1.0",
        "artifacts": [{"report": {"path": "Sample.Report"}}],
    }), encoding="utf-8")
    (report / "definition").mkdir(parents=True, exist_ok=True)
    (report / "definition.pbir").write_text(json.dumps({
        "version": "4.0",
        "datasetReference": {"byPath": {"path": "../Sample.SemanticModel"}},
    }), encoding="utf-8")
    (report / "definition" / "version.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0",
    }), encoding="utf-8")
    (report / "definition" / "report.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json",
        "themeCollection": {"baseTheme": {"name": "CY24SU10", "type": "SharedResources"}},
    }), encoding="utf-8")
    theme_path = report / "StaticResources" / "RegisteredResources" / "Theme.json"
    theme_path.parent.mkdir(parents=True, exist_ok=True)
    theme_path.write_text(json.dumps({"name": "Corp", "dataColors": ["#118DFF", "#12239E"]}), encoding="utf-8")

    pages_dir = report / "definition" / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    (pages_dir / "pages.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": list(pages),
    }), encoding="utf-8")
    for idx, pid in enumerate(pages, start=1):
        pdir = pages_dir / pid
        vdir = pdir / "visuals" / f"v{idx}"
        vdir.mkdir(parents=True, exist_ok=True)
        (pdir / "page.json").write_text(json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.0.0/schema.json",
            "name": pid,
            "displayName": f"Page {idx}",
            "width": 640,
            "height": 480,
        }), encoding="utf-8")
        (vdir / "visual.json").write_text(json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
            "name": f"v{idx}",
            "position": {"x": 20, "y": 20, "width": 200, "height": 120, "z": 1},
            "visual": {"visualType": "card", "objects": {}, "visualContainerObjects": {}},
        }), encoding="utf-8")
    (model / "definition" / "tables").mkdir(parents=True, exist_ok=True)
    (model / "definition.pbism").write_text(json.dumps({"version": "4.2"}), encoding="utf-8")
    (model / "definition" / "model.tmdl").write_text("model Model\n\tculture: en-US\n", encoding="utf-8")
    (model / "definition" / "tables" / "Sales.tmdl").write_text(
        "table Sales\n\tmeasure Revenue = SUM(Sales[Amount])\n\t\tformatString: \"$#,0\"\n",
        encoding="utf-8",
    )
    return report

