"""Meaning checks in `vqs gate`, and the main commands as MCP tools."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from vqs import colours, gate, meaning
from vqs.mcp.server import INSTRUCTIONS, _dispatch
from vqs.repair.decisions import ANSWERS_SCHEMA

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "contoso-retail"
KPI, TABLE, MAP = "card-ab236b8f", "product-opportunity", "sales-by-country"


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("base", "head"):
        shutil.copytree(EXAMPLE, tmp_path / name)
    return tuple(tmp_path / n / "Contoso Retail.Report" for n in ("base", "head"))


def _edit(report, visual, *swaps):
    path = next(report.rglob(f"visuals/{visual}/visual.json"))
    text = path.read_text(encoding="utf-8")
    for old, new in swaps:
        assert old in text, old
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


def _rules(found):
    return [p["rule"] for p in found["problems"]], [n["rule"] for n in found["notes"]]


def test_identical_and_harmless_changes_are_silent(pair):
    head = pair[1]
    assert _rules(meaning.compare(*pair)) == ([], [])
    _edit(head, KPI, ("#BE123C", "#EF5278"))  # another red
    assert _rules(meaning.compare(*pair)) == ([], [])


@pytest.mark.parametrize("new", ["#F1F5F9", "#16A34A"])  # neutral, and red turned green
def test_lost_red_kpi_fails_the_gate_and_can_be_accepted(pair, new):
    base, head = pair
    _edit(head, KPI, ("#BE123C", new))
    result = gate.run(str(head), baseline=base)
    lost = [i for i in result["new"] if i["check"] == "meaning.status_colour_lost"]
    assert result["verdict"] == "fail" and len(lost) == 1 and lost[0]["visual"] == KPI
    assert "was red (#BE123C)" in lost[0]["message"] and new in lost[0]["message"]
    answers = {"schema": ANSWERS_SCHEMA, "owner": "owner", "source_sha256": result["source_sha256"],
               "answers": [{"decision_id": i["decision_id"], "option": "accept"} for i in result["new"]]}
    assert gate.run(str(head), baseline=base, decisions=answers)["verdict"] == "pass"


def test_scale_must_agree_with_the_text(pair):
    base, head = pair
    swap = (("#DCE8FC", "#TMP"), ("#1F56BB", "#DCE8FC"), ("#TMP", "#1F56BB"))
    _edit(head, MAP, *swap)
    assert _rules(meaning.compare(base, head)) == (["scale_contradicts_text"], [])
    _edit(head, MAP, ("darker = higher", "lighter = higher"))  # the text was corrected with it
    assert _rules(meaning.compare(base, head)) == ([], ["scale_reversed", "words_changed"])


def _page_goes_dark(monkeypatch, head):
    real = colours.tokens
    monkeypatch.setattr(colours, "tokens", lambda r: {**real(r), "background": "#111C2E" if Path(r) == head else "#FFFFFF"})


def test_scale_that_turns_with_dark_mode_is_only_a_note(pair, monkeypatch):
    base, head = pair
    for report in pair:
        _edit(report, MAP, ("darker = higher", "sales"))
    _edit(head, MAP, ("#DCE8FC", "#TMP"), ("#1F56BB", "#DCE8FC"), ("#TMP", "#1F56BB"))
    assert gate.run(str(head), baseline=base, style_only=True)["verdict"] == "fail"  # same page colour: really reversed
    _page_goes_dark(monkeypatch, head)
    result = gate.run(str(head), baseline=base, style_only=True)
    assert result["verdict"] == "pass" and any("like the page background" in n for n in result["meaning"]["notes"])


def test_gold_ramp_is_one_colour_but_red_to_pale_red_is_a_signal():
    assert not colours.is_diverging("#BFA154", "#F8E5B9") and not colours.is_diverging("#F8E5B9", "#BFA154")
    assert colours.is_diverging("#D64550", "#F7DCDE") and colours.is_diverging("#BFA154", "#1F56BB")


@pytest.mark.parametrize("ground,rules", [("#1C3050", []), ("#5A0000", ["background_became_colour"]),
                                          ("#A8E6A0", ["background_became_colour"])])
def test_dark_navy_is_a_surface_but_dark_red_is_not(pair, ground, rules):
    for report, colour in zip(pair, ("#F3F4F6", ground)):
        path = next(report.rglob("pages/*/page.json"))
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.setdefault("objects", {})["background"] = [
            {"properties": {"color": {"solid": {"color": {"expr": {"Literal": {"Value": f"'{colour}'"}}}}}}}]
        path.write_text(json.dumps(doc), encoding="utf-8")
    assert [r for r in _rules(meaning.compare(*pair))[0] if "background" in r] == rules


def test_red_rule_on_a_dark_row_is_unreadable(pair):
    base, head = pair
    path = next(head.rglob(f"visuals/{TABLE}/visual.json"))
    doc = json.loads(path.read_text(encoding="utf-8"))
    row = doc["visual"]["objects"]["values"][0]["properties"]
    row["backColorPrimary"] = {"solid": {"color": {"expr": {"Literal": {"Value": "'#111C2E'"}}}}}
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert _rules(meaning.compare(base, head))[0] == ["status_colour_unreadable"]


def test_changed_data_is_a_note_and_fails_only_style_only_work(pair):
    base, head = pair
    path = next(head.rglob(f"visuals/{TABLE}/visual.json"))
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["filterConfig"] = {"filters": [{"name": "extra"}]}
    path.write_text(json.dumps(doc), encoding="utf-8")
    table = next((head.parent / "Contoso Retail.SemanticModel").rglob("*.tmdl"))
    table.write_text(table.read_text(encoding="utf-8") + "\n/// changed\n", encoding="utf-8")
    result = gate.run(str(head), baseline=base)
    assert not [i for i in result["new"] if i["check"].startswith("meaning.")]
    notes = " ".join(result["meaning"]["notes"])
    assert f"{TABLE}: filters changed" in notes and "semantic model files changed" in notes
    strict = gate.run(str(head), baseline=base, style_only=True)
    assert strict["verdict"] == "fail"
    assert {"meaning.filters_changed", "meaning.model_changed"} <= {i["check"] for i in strict["new"]}


def test_stored_baseline_never_claims_a_meaning_check(pair, tmp_path):
    from vqs.cli import main

    base, head = pair
    stored = tmp_path / "baseline.json"
    _edit(head, KPI, ("#BE123C", "#F1F5F9"))
    assert main(["gate", str(head), "--baseline", str(base), "--emit-baseline", str(stored)]) == 1
    assert "meaning." not in stored.read_text(encoding="utf-8")
    assert gate.run(str(head), baseline=stored)["meaning"]["status"] == "not_checked"
    assert gate.run(str(head), baseline=stored, style_only=True)["verdict"] == "blocked"


@pytest.mark.parametrize("objects", [None, "text", []])
def test_visual_without_usable_formatting_does_not_crash(pair, objects):
    for report in pair:
        path = next(report.rglob(f"visuals/{MAP}/visual.json"))
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["visual"]["objects"] = objects
        path.write_text(json.dumps(doc), encoding="utf-8")
    assert _rules(meaning.compare(*pair)) == ([], [])


@pytest.mark.parametrize("bad", ["[]", '{"visual": []}'])
def test_malformed_visual_blocks(pair, bad):
    base, head = pair
    next(head.rglob(f"visuals/{KPI}/visual.json")).write_text(bad, encoding="utf-8")
    assert gate.run(str(head), baseline=base)["verdict"] == "blocked"
    with pytest.raises(ValueError):
        meaning.compare(base, head)


def test_mcp_main_path(pair, tmp_path, monkeypatch):
    base, head = pair
    valid = {"status": "valid", "errorCount": 0, "warningCount": 0, "errors": [], "warnings": [],
             "diagnostics_full": {"errors": [], "warnings": []}}
    monkeypatch.setattr("vqs.powerbi.author.mscli.validate", lambda *a, **k: valid)
    monkeypatch.setattr("vqs.agent_edit._cli", lambda *a: {"data": {"property": {"type": "number"}}}
                        if a[0] == "formatting" else {"data": {"expr": {"Literal": {"Value": "1D"}}}})
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "state"))
    assert KPI in _dispatch("vqs_xray", {"report_dir": str(head), "brief": True})["brief"]
    dry = _dispatch("vqs_set", {"report_dir": str(head), "apply": ["all"], "dry_run": True})
    assert dry["verdict"] == "pass" and "nothing was written" in dry["lines"][-1]
    assert _dispatch("vqs_set", {"report_dir": str(head)})["verdict"] == "blocked"
    done = _dispatch("vqs_restyle", {"report_dir": str(head), "brand": "#0B5FFF,#FF7A00", "mode": "dark",
                                     "out": str(tmp_path / "dark")})
    assert done["verdict"] == "pass" and done["warnings"] == []
    again = _dispatch("vqs_restyle", {"report_dir": str(head), "out": str(tmp_path / "dark")})
    assert again["verdict"] == "blocked" and again["blocked_reasons"]
    both = _dispatch("vqs_restyle", {"report_dir": str(head), "brand": "#0B5FFF", "palette": "petrol-gold"})
    assert both["verdict"] == "blocked"
    copy = str(tmp_path / "dark" / "Contoso Retail.Report")
    checked = _dispatch("vqs_gate", {"report_dir": copy, "baseline": str(base), "style_only": True})
    assert not [i for i in checked["new"] if i["check"].startswith("meaning.")], checked["new"]
    assert checked["meaning"]["status"] == "checked"
    for tool in ("vqs_check", "vqs_xray", "vqs_set", "vqs_restyle", "vqs_gate"):
        assert tool in INSTRUCTIONS
