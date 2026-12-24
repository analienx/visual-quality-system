"""Padding-aware measurements and repairs without expanding the write allowlist."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.test_wp62_page_optimizer import _page
from vqs.visual.composition import _extract_padding
from vqs.visual.spacing_audit import audit_spacing

SOURCE = Path(__file__).parent / "powerbi" / "fixtures" / "mini_report"


def _report(tmp_path: Path) -> Path:
    target = tmp_path / "A.Report"
    shutil.copytree(SOURCE, target)
    return target



def _slot(value):
    return {"expr": {"Literal": {"Value": value}}}


def _padding(**values):
    return {"padding": [{"properties": {k: _slot(v) for k,v in values.items()}}]}


@pytest.mark.parametrize("kind", ["scoped","multiple","conditional","quoted","negative","boolean"])
def test_padding_is_not_claimed_for_ambiguous_or_invalid_declarations(kind):
    vco = _padding(left="8D")
    entry = vco["padding"][0]
    if kind == "scoped":
        entry["selector"] = {"metadata":"Sales.Revenue"}
    elif kind == "multiple":
        vco["padding"].append({"properties":{"left":_slot("12D")}})
    elif kind == "conditional":
        entry["properties"]["left"]["expr"]["Conditional"] = {}
    elif kind == "quoted":
        entry["properties"]["left"] = _slot("'8'")
    elif kind == "negative":
        entry["properties"]["left"] = _slot("-8D")
    else:
        entry["properties"]["left"] = _slot(True)
    assert all(v is None for v in _extract_padding(vco).values())


def test_single_default_explicit_padding_preserves_zero_and_unknown():
    assert _extract_padding(_padding(left="0D", right="8.5D")) == {
        "top":None,"right":8.5,"bottom":None,"left":0.0}














def test_unknown_padding_on_other_side_is_not_measured_peer_drift():
    page = _page([20,144], width=280)
    page["visuals"][0]["padding"] = {"left":8}
    page["visuals"][1]["padding"] = {"right":8}
    assert not any(f["subtype"]=="peer_padding_inconsistency" for f in audit_spacing([page])["findings"])
    page["visuals"][1]["padding"]["left"] = 12
    hit = next(f for f in audit_spacing([page])["findings"] if f["subtype"]=="peer_padding_inconsistency")
    assert hit["measured_discrepancy"]["differing_sides"] == ["left"]












def test_scoped_hidden_title_composition_does_not_claim_default_style(tmp_path):
    from vqs.pbir import read_report_files
    from vqs.visual.composition import composition_facts

    report = _report(tmp_path)
    path = report/"definition/pages/P1/visuals/cardx/visual.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"]["visualContainerObjects"] = {"title":[{"selector":{"metadata":"Sales.Revenue"},
        "properties":{"show":_slot("false"),"fontSize":_slot("20D"),"fontFamily":_slot("'Arial'")}}]}
    path.write_text(json.dumps(doc),encoding="utf-8")
    page = next(p for p in composition_facts(read_report_files(report)) if p["page"]=="P1")
    card = next(v for v in page["visuals"] if v["visual"]=="cardx")
    assert card["title_shown"] is card["title_font_size"] is card["title_font_family"] is None


















