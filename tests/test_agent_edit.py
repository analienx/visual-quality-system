"""vqs set: all-or-nothing batch edits encoded by Microsoft's catalog; xray --brief stays short."""
import json
import shutil
from pathlib import Path

from vqs import agent_edit

FIXTURE = Path(__file__).parent / "powerbi/fixtures/mini_report"


def _fake_cli(*args):
    if args[:2] == ("formatting", "describe-property"):
        _, _, _vtype, obj, prop = args
        if prop == "missing":
            return {"error": {"message": "not found", "details": {"availableProperties": ["fontSize"]}}}
        source = {"_source": "visualContainerObjects"} if obj == "border" else {}
        return {"data": {"property": {"type": "numeric"}, **source}}
    kind, value = args[3], args[4]
    return {"data": {"expr": {"Literal": {"Value": f"{value}{'D' if kind == 'number' else ''}"}}}}


def _visual(report, name):
    return next(report.glob(f"definition/pages/*/visuals/{name}/visual.json"))


def test_set_writes_all_or_nothing_and_places_container_objects(tmp_path, monkeypatch):
    report = tmp_path / "R.Report"
    shutil.copytree(FIXTURE, report)
    monkeypatch.setattr(agent_edit, "_cli", _fake_cli)
    monkeypatch.setattr(agent_edit, "_report_dir", lambda r: Path(r))
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: {"status": "valid", "errors": [], "warnings": []})
    name = _visual(report, "*").parent.name
    before = _visual(report, name).read_bytes()

    out, rc = agent_edit.set_properties(report, [f"{name} labels.missing=1", "ghost labels.fontSize=9"])
    assert rc == 2 and "Available: fontSize" in out[0] and "no such visual" in out[1]
    assert _visual(report, name).read_bytes() == before  # an error anywhere writes nothing

    out, rc = agent_edit.set_properties(report, [f"{name} labels.fontSize=12", f"{name} border.radius=8"])
    assert rc == 0 and out[-1].startswith("validate: valid")
    doc = json.loads(_visual(report, name).read_text(encoding="utf-8"))
    assert doc["visual"]["objects"]["labels"][0]["properties"]["fontSize"]["expr"]["Literal"]["Value"] == "12D"
    assert doc["visual"]["visualContainerObjects"]["border"][0]["properties"]["radius"]["expr"]["Literal"]["Value"] == "8D"


def test_unparseable_line_is_refused():
    out, rc = agent_edit.set_properties(FIXTURE, ["just words"])
    assert rc == 2 and "cannot parse" in out[0]


def test_brief_is_short_and_shows_values_as_set_takes_them():
    report = Path(__file__).parents[1] / "examples/contoso-retail"
    candidates = sorted(report.glob("*.pbip")) if report.exists() else []
    text = agent_edit.brief(candidates[0] if candidates else FIXTURE)
    assert len(text) < 16_000  # ~4K tokens: the whole point is one cheap read
    assert "vqs set REPORT" in text and "All-or-nothing" in text
    assert not any(token.endswith(("D", "L")) and token.split("=")[-1][:-1].isdigit()
                   for token in text.split() if "=" in token)  # 8D/1L would not round-trip through vqs set


def test_literal_is_typeable():
    lit = agent_edit._literal
    assert lit({"expr": {"Literal": {"Value": "8D"}}}) == "8"
    assert lit({"expr": {"Literal": {"Value": "1L"}}}) == "1"
    assert lit({"expr": {"Literal": {"Value": "'solid'"}}}) == "solid"
    assert lit({"solid": {"color": {"expr": {"Literal": {"Value": "'#1E4E79'"}}}}}) == "#1E4E79"
    assert lit({"expr": {"Measure": {}}}) == "(expression)" and lit(None) is None


def test_malformed_visual_json_blocks_set_and_brief(tmp_path, monkeypatch):
    import pytest

    report = tmp_path / "R.Report"
    shutil.copytree(FIXTURE, report)
    monkeypatch.setattr(agent_edit, "_report_dir", lambda r: Path(r))
    target = _visual(report, "*")
    for bad in ("{not json", "[1, 2]"):
        target.write_text(bad, encoding="utf-8")
        out, rc = agent_edit.set_properties(report, ["any labels.fontSize=9"])
        assert rc == 2 and "unreadable" in out[0]
        with pytest.raises(ValueError, match="unreadable"):
            agent_edit.brief(report)
