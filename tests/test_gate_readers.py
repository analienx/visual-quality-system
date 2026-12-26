"""`vqs gate` names what a change newly makes readers misunderstand, and nothing that was there before."""
import json
import shutil
from pathlib import Path

import pytest

from vqs.gate import run

DEMO = Path(__file__).resolve().parents[1] / "examples/contoso-retail-verified"
PAGES = "Contoso Retail.Report/definition/pages"


@pytest.fixture
def copies(tmp_path):
    for name in ("before", "after"):
        shutil.copytree(DEMO, tmp_path / name, ignore=shutil.ignore_patterns("evidence", "*.abf"))
    return tmp_path / "before", tmp_path / "after"


def _edit(root, visual, obj, prop, value, section="objects"):
    path = next((root / PAGES).glob(f"*/visuals/{visual}/visual.json"))
    doc = json.loads(path.read_text(encoding="utf-8"))
    rows = doc["visual"].setdefault(section, {}).setdefault(obj, [])
    if not rows:
        rows.append({"properties": {}})
    rows[0]["properties"][prop] = {"expr": {"Literal": {"Value": value}}}
    path.write_text(json.dumps(doc), encoding="utf-8")


def _new(before, after):
    result = run(str(after), baseline=before)
    return result["verdict"], [i for i in result["new"] if i["check"].startswith("meaning.readers.")]


def test_a_relationship_switched_off_fails_and_names_every_chart(copies):
    before, after = copies
    rel = after / "Contoso Retail.SemanticModel/definition/relationships.tmdl"
    text = rel.read_text(encoding="utf-8")
    assert "relationship factSales_store\n" in text
    rel.write_text(text.replace("relationship factSales_store\n", "relationship factSales_store\n\tisActive: false\n"), encoding="utf-8")
    verdict, new = _new(before, after)
    assert verdict == "fail" and len(new) == 8  # all of them: a short list with "and 3 more" hid the agent's own chart
    assert any("“Regional performance” shows the same Reporting Year Sales for every Region" in i["message"] for i in new)
    assert all("Fix: " in i["message"] and i["decision_id"] for i in new)


def test_a_known_problem_stays_known_when_its_title_changes(copies):
    before, after = copies
    for root in copies:
        _edit(root, "6eef7fa2804207db6a94", "valueAxis", "start", "4000000D")
    _edit(after, "6eef7fa2804207db6a94", "title", "text", "'Sales per brand'", "visualContainerObjects")
    assert _new(before, after)[1] == []
    _edit(after, "2c82531fad7beac43747", "valueAxis", "start", "1000000D")
    assert any("“Sales by subcategory” starts at 1,000,000" in i["message"] for i in _new(before, after)[1])


def test_a_copy_without_its_model_blocks_and_says_what_to_copy(copies):
    before, after = copies
    shutil.rmtree(next(before.glob("*.SemanticModel")))
    result = run(str(next(after.glob("*.Report"))), baseline=next(before.glob("*.Report")))
    assert result["verdict"] == "blocked"
    assert result["reason"].startswith("baseline:") and "copy the whole project folder" in result["reason"]
