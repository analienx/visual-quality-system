"""R6-E07: Microsoft-guided authoring with explicit fallback.

Oracle A07 (portable wiring): backend selection, Microsoft validation
adjudication, and repair integration through the public repair route
with a fake CLI port (fake-port tests prove wiring only; the hosted
real-CLI lane in .github/workflows/authoring.yml attempts the genuine
tool). Microsoft failures never silently fall back; warnings block
unless explicitly allowed; every record states the Desktop/render
limit. Model-target plans fail closed on the public path and the
executor cannot touch model bytes (no silent TMDL fallback under a
live authoritative session).
"""
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from vqs.powerbi.author import adapter, mscli

VQS_BIN = shutil.which("vqs")
needs_vqs = pytest.mark.skipif(VQS_BIN is None,
                               reason="installed vqs entry point not on PATH")

SCHEMA_REPORT = ("https://developer.microsoft.com/json-schemas/fabric/item/"
                 "report/definition/report/3.3.0/schema.json")
SCHEMA_INDEX = ("https://developer.microsoft.com/json-schemas/fabric/item/"
                "report/definition/pagesMetadata/1.1.0/schema.json")
VISUAL_REL = "definition/pages/P1/visuals/v1/visual.json"
LEAF = ["visual", "objects", "categoryAxis", 0, "properties",
        "labelPrecision", "expr", "Literal", "Value"]
MODEL_TEXT = "table T\n\n\tmeasure Good = 1\n"


def _probe(available: bool) -> dict[str, Any]:
    return {"tool": "powerbi-report-author", "available": available,
            "path": "C:/tool" if available else None,
            "version": "9.9" if available else None,
            "probe_command": ["powerbi-report-author", "--help"],
            "returncode": 0 if available else None, "note": None}


def _validation(status: str, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "tool": "powerbi-report-author", "command": ["x"], "status": status,
        "returncode": 0 if status == "valid" else 1, "errors": [],
        "warnings": [], "raw_tail": "tail", "note": None}
    base.update(extra)
    return base


def _project(root: Path) -> tuple[Path, Path]:
    proj = root / "proj"
    report = proj / "original.Report"
    visual_dir = report / "definition" / "pages" / "P1" / "visuals" / "v1"
    visual_dir.mkdir(parents=True)
    definition = report / "definition"
    (definition / "pages" / "pages.json").write_text(
        json.dumps({"$schema": SCHEMA_INDEX, "pageOrder": ["P1"]}),
        encoding="utf-8")
    (definition / "pages.json").write_text(
        json.dumps({"pageOrder": ["P1"]}), encoding="utf-8")
    (definition / "version.json").write_text(json.dumps(
        {"$schema": ("https://developer.microsoft.com/json-schemas/fabric/item/"
                    "report/definition/versionMetadata/1.0.0/schema.json"),
         "version": "2.0.0"}), encoding="utf-8")
    (definition / "report.json").write_text(json.dumps(
        {"$schema": SCHEMA_REPORT, "layoutOptimization": "None",
         "themeCollection": {}}), encoding="utf-8")
    (definition / "pages" / "P1" / "page.json").write_text(
        json.dumps({"displayName": "P1", "width": 1280, "height": 720}),
        encoding="utf-8")
    (visual_dir / "visual.json").write_text(json.dumps({
        "name": "v1",
        "position": {"x": 0, "y": 0, "width": 100, "height": 100, "z": 1},
        "visual": {"visualType": "barChart",
                   "objects": {"categoryAxis": [{"properties": {
                       "labelPrecision": {"expr": {"Literal": {
                           "Value": "2"}}}}}]}}}), encoding="utf-8")
    tables = proj / "Model.SemanticModel" / "tables"
    tables.mkdir(parents=True)
    (tables / "T.tmdl").write_text(MODEL_TEXT, encoding="utf-8")
    plan = {"operations": [{
        "type": "axis.tick_format",
        "selector": {"page": "P1", "visual": "v1"},
        "target": "visual", "path": list(LEAF), "value": "3",
        "writes": [VISUAL_REL]}],
        "rollback": "re-materialize from original",
        "write_targets": [VISUAL_REL]}
    (proj / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return proj, report




def test_select_explicit_and_auto() -> None:
    """Policy selection is recorded and never silent."""
    assert adapter.select("microsoft", _probe(False))["backend"] == "microsoft"
    assert adapter.select("direct", _probe(True))["backend"] == "direct"
    auto_hit = adapter.select("auto", _probe(True))
    assert auto_hit["backend"] == "microsoft"
    auto_miss = adapter.select("auto", _probe(False))
    assert auto_miss["backend"] == "direct"
    assert "fallback" in auto_miss["reason"]
    with pytest.raises(ValueError):
        adapter.select("sometimes", _probe(True))








def test_mscli_port_is_total_without_tool() -> None:
    """Probe/validate degrade honestly when the tool is absent."""
    missing = "definitely-not-a-real-tool-name-xyz"
    probed = mscli.probe(tool=missing)
    assert probed["available"] is False
    assert probed["path"] is None
    assert mscli.validate("candidate", tool=missing)["status"] == "missing"














@pytest.mark.skipif(os.name != "posix",
                    reason="exec-bit stub needs posix")
def test_mscli_validate_argv_pinned(tmp_path: Path) -> None:
    """The real port execs [tool, validate, path] verbatim."""
    witness = tmp_path / "argv.txt"
    stub = tmp_path / "powerbi-report-author"
    stub.write_text(
        f'#!/bin/sh\necho "$@" > "{witness}"\n'
        'echo \'{"data":{"result":"succeeded","errorCount":0,"warningCount":0}}\'\n'
        'exit 0\n',
                    encoding="utf-8")
    stub.chmod(0o755)
    decided = mscli.validate(str(tmp_path), tool=str(stub))
    assert decided["status"] == "valid"
    assert decided["command"] == [str(stub), "validate", str(tmp_path)]
    assert witness.read_text(encoding="utf-8").split() == [
        "validate", str(tmp_path)]


def _schema_result(unreachable) -> dict:
    if unreachable == "mixed":  # a real warning beside a failed schema fetch
        out = {"data": {"result": "succeededWithWarnings", "errorCount": 0, "warningCount": 2,
                        "diagnostics": {
                            "PBIR_SCHEMA_UNREACHABLE": {"severity": "warning", "items": [{"message": "x"}]},
                            "PBIR_OTHER": {"severity": "warning", "items": [{"message": "real"}]}}}}
        return {"returncode": 0, "stdout": json.dumps(out), "stderr": "", "note": None}
    if not unreachable:
        out = {"data": {"result": "succeeded", "errorCount": 0, "warningCount": 0}}
    else:
        out = {"data": {"result": "succeededWithWarnings", "errorCount": 0, "warningCount": 1,
                        "diagnostics": {"PBIR_SCHEMA_UNREACHABLE": {
                            "severity": "warning", "items": [{"message": "schema not fetched"}]}}}}
    return {"returncode": 0, "stdout": json.dumps(out), "stderr": "", "note": None}


@pytest.mark.parametrize(("sequence", "status", "retries", "warned"), [
    ([True, False], "valid", 1, False),        # transient: second run is clean
    ([True, True, True], "valid", 2, True),     # still offline: warning kept, never a silent pass
    ([False], "valid", 0, False),
    (["mixed", False], "valid", 1, False),     # an outage is retried even beside a real warning
])
def test_mscli_retries_only_unreachable_schemas(monkeypatch, sequence, status, retries, warned):
    calls = iter(sequence)
    monkeypatch.setattr(mscli, "_run", lambda argv, timeout: _schema_result(next(calls)))
    monkeypatch.setattr(mscli.shutil, "which", lambda tool: "tool")
    monkeypatch.setattr(mscli.time, "sleep", lambda s: None)
    decided = mscli.validate("candidate")
    assert (decided["status"], decided["schema_retries"], bool(decided["warnings"])) == (
        status, retries, warned)


