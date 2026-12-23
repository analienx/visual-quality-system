"""Paired Microsoft validation: inheritance without false approval or source mutation."""
from __future__ import annotations

import json
from pathlib import Path

SCHEMA_REPORT = ("https://developer.microsoft.com/json-schemas/fabric/item/"
                 "report/definition/report/3.3.0/schema.json")


SCHEMA_INDEX = ("https://developer.microsoft.com/json-schemas/fabric/item/"
                "report/definition/pagesMetadata/1.1.0/schema.json")


SCHEMA_VERSION = ("https://developer.microsoft.com/json-schemas/fabric/item/"
                  "report/definition/versionMetadata/1.0.0/schema.json")


VISUAL = "definition/pages/P1/visuals/v1/visual.json"


def _project(root: Path, model_text: str | None) -> tuple[Path, Path]:
    proj = root / "proj"
    report = proj / "original.Report"
    visual_dir = report / "definition" / "pages" / "P1" / "visuals" / "v1"
    visual_dir.mkdir(parents=True)
    definition = report / "definition"
    (definition / "pages" / "pages.json").write_text(
        json.dumps({"$schema": SCHEMA_INDEX, "pageOrder": ["P1"]}),
        encoding="utf-8")
    (definition / "version.json").write_text(
        json.dumps({"$schema": SCHEMA_VERSION, "version": "2.0.0"}),
        encoding="utf-8")
    (definition / "report.json").write_text(json.dumps({
        "$schema": SCHEMA_REPORT, "layoutOptimization": "None",
        "themeCollection": {}}), encoding="utf-8")
    (definition / "pages" / "P1" / "page.json").write_text(
        json.dumps({"displayName": "P1", "width": 1280, "height": 720}),
        encoding="utf-8")
    (visual_dir / "visual.json").write_text(json.dumps({
        "name": "v1",
        "position": {"x": 0, "y": 0, "width": 100, "height": 100, "z": 1},
        "visual": {"visualType": "barChart", "objects": {"categoryAxis": [{
            "properties": {"labelPrecision": {"expr": {"Literal": {
                "Value": "2"}}}}}]}}}), encoding="utf-8")
    (report / "definition.pbir").write_text(json.dumps(
        {"datasetReference": {"byPath":
                              {"path": "../Model.SemanticModel"}}}),
        encoding="utf-8")
    model = proj / "Model.SemanticModel"
    if model_text is not None:
        # Realistic SemanticModel project: definition/ TMDL plus
        # project metadata, plus an ephemeral .pbi local cache that
        # staging must never import.
        definition = model / "definition"
        tables = definition / "tables"
        tables.mkdir(parents=True)
        (tables / "T.tmdl").write_text(model_text, encoding="utf-8")
        (model / ".platform").write_text(
            json.dumps({"$schema": ("https://developer.microsoft.com/"
                                    "json-schemas/fabric/item/platform/"
                                    "properties/1.0.0/schema.json")}),
            encoding="utf-8")
        (model / "definition.pbism").write_text(
            json.dumps({"version": "1.0"}), encoding="utf-8")
        (model / "diagramLayout.json").write_text(
            json.dumps({"nodes": []}), encoding="utf-8")
        cache = model / ".pbi" / "cache"
        cache.mkdir(parents=True)
        (cache / "localSettings.json").write_text(
            json.dumps({"ephemeral": True}), encoding="utf-8")
    return report, model




def _pair(tmp_path):
    original, _ = _project(tmp_path / "original", "table T\n")
    candidate, _ = _project(tmp_path / "candidate", "table T\n")
    path = candidate / VISUAL
    doc = json.loads(path.read_text())
    doc["visual"]["objects"]["categoryAxis"][0]["properties"][
        "labelPrecision"]["expr"]["Literal"]["Value"] = "3"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return original, candidate


def _result(path, inherited=True, *, new_warning=False, new_error=False):
    # Both reports generate the same diagnostic with different absolute paths.
    diagnostics = [f"PBIR_INHERITED: unreadable from {path / VISUAL}"] if inherited else []
    if new_error:
        diagnostics += ["PBIR_NEW: introduced bad visual type"]
    warnings = [f"PBIR_WARNING: short label in {path / VISUAL}"]
    if new_warning:
        warnings += ["PBIR_NEW_WARNING: category label was cut"]
    return {
        "status": "invalid" if diagnostics else "valid",
        "errors": diagnostics,
        "warnings": warnings,
        "errorCount": len(diagnostics),
        "warningCount": len(warnings),
    }


















def test_mscli_keeps_full_diagnostics_separate_from_bounded_summary():
    from vqs.powerbi.author.mscli import _structured
    msg="Theme file name mismatch in very long local project: " + "x"*370
    data={"data":{"result":"failed","errorCount":1,"warningCount":0,
                  "diagnostics":{"PBIR_THEME_FILE_NAME_MISMATCH":{
                      "severity":"error","items":[{"message":msg}]}}}}
    result=_structured(json.dumps(data),1)
    assert result["status"]=="invalid"
    assert len(result["errors"][0])==300
    assert result["diagnostics_full"]["errors"]==[
        "PBIR_THEME_FILE_NAME_MISMATCH: " + msg]


def test_cli_oversized_message_is_shortened_but_still_counts():
    from vqs.powerbi.author.mscli import _structured
    msg="x"*5000
    data={"data":{"result":"failed","errorCount":1,"warningCount":0,
                  "diagnostics":{"TOO_LARGE":{"severity":"error",
                                               "items":[{"message":msg}]}}}}
    result=_structured(json.dumps(data),1)
    assert result["status"] == "invalid" and result["errorCount"] == 1
    assert max(map(len, result["diagnostics_full"]["errors"])) < 4200






