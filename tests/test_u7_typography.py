"""P1-U7: typography declaration rule semantics and proven format ops.

Item 27: explicit values proven different fail; mixed explicit/inherited
with an unknown effective value is unknown (needs_render_evidence),
never a visual-quality fail; all-default passes; proved-equal effectives
pass with a hygiene-only notice; proved-different effectives fail.
Item 28: hygiene stays separate from the verdict. Item 29: narrow typed
format.unset_override / format.set_explicit ops bind, apply, verify,
and synthesize only with a proved effective value plus named provenance.
"""
import json
from pathlib import Path

from vqs.design_rules import format_declaration_consistency
from vqs.repair.allowlist import validate_plan
from vqs.repair.synthesize import synthesize_plan

COHORT = "slicer/header.textSize"


def _reading(visual: str, value, effective=None) -> dict:
    entry: dict = {"cohort": COHORT, "visual": visual,
                   "page": "P1", "value": value}
    if effective is not None:
        entry["effective"] = effective
    return entry


# Rule semantics (item 27) -----------------------------------------------


def test_explicit_values_proven_different_fail() -> None:
    failed = format_declaration_consistency(
        [_reading("a", 10), _reading("b", 12)])
    assert failed["status"] == "fail"
    assert failed["evidence"]["conflicts"][0]["kind"] == "divergent_values"


def test_mixed_unknown_effective_is_unknown_not_fail() -> None:
    result = format_declaration_consistency(
        [_reading("a", None), _reading("b", 11)])
    assert result["status"] == "unknown"
    assert "needs_render_evidence" in result["evidence"]["reason"]
    assert result["evidence"]["pending"][0]["kind"] == "mixed_declaration"
    assert result["evidence"]["conflicts"] == []


def test_all_default_passes() -> None:
    result = format_declaration_consistency(
        [_reading("a", None), _reading("b", None)])
    assert result["status"] == "pass"
    assert result["evidence"]["conflicts"] == []
    assert result["evidence"]["pending"] == []
    assert result["evidence"]["hygiene"] == []


def test_proved_equal_effective_passes_with_hygiene_notice() -> None:
    result = format_declaration_consistency(
        [_reading("a", None, 11), _reading("b", 11)])
    assert result["status"] == "pass"
    assert result["evidence"]["conflicts"] == []
    assert result["evidence"]["pending"] == []
    assert len(result["evidence"]["hygiene"]) == 1
    assert "format.unset_override" in result["evidence"]["hygiene"][0]["note"]


def test_proved_different_effective_fails() -> None:
    failed = format_declaration_consistency(
        [_reading("a", None, 10), _reading("b", None, 12)])
    assert failed["status"] == "fail"
    assert (failed["evidence"]["conflicts"][0]["kind"]
            == "divergent_effective_values")


def test_explicit_disagreement_wins_over_unknown() -> None:
    failed = format_declaration_consistency(
        [_reading("a", 10), _reading("b", 12), _reading("c", None)])
    assert failed["status"] == "fail"
    assert failed["evidence"]["conflicts"][0]["kind"] == "divergent_values"


def test_literal_forms_share_hygiene_only() -> None:
    result = format_declaration_consistency(
        [_reading("a", 10), _reading("b", "10")])
    assert result["status"] == "pass"
    assert len(result["evidence"]["hygiene"]) == 1


def test_invalid_effective_is_unknown() -> None:
    assert format_declaration_consistency(
        [_reading("a", None, {"guessed": 1})])["status"] == "unknown"


def test_uniform_explicit_passes_clean() -> None:
    result = format_declaration_consistency(
        [_reading("a", 10), _reading("b", 10)])
    assert result["status"] == "pass"
    assert result["evidence"]["hygiene"] == []


# Recipe bindings (item 29) -----------------------------------------------

PROP = ["visual", "objects", "labels", 0, "properties", "fontSize"]


def _doc(value) -> dict:
    return {"name": "cardx",
            "position": {"x": 1, "y": 2, "width": 3, "height": 4},
            "visual": {"visualType": "card",
                       "objects": {"labels": [{"properties": {
                           "fontSize": {"expr": {"Literal": {
                               "Value": value}}}}}]}}}


def _unset(old, effective, proof="render:adapter/run-1") -> dict:
    # Sealed-finding bindings carry top-level page/visual plus "op"
    # (the U1 leaf convention); plan operations additionally need
    # "type" and the selector. Both keys ride along; each consumer
    # reads its own convention and ignores the other.
    return {"op": "format.unset_override", "type": "format.unset_override",
            "target": "visual",
            "page": "P1", "visual": "cardx",
            "selector": {"page": "P1", "visual": "cardx"},
            "path": list(PROP), "old": old, "effective": effective,
            "proof": proof,
            "writes": ["definition/pages/P1/visuals/cardx/visual.json"]}


def _setter(old, value, effective, proof="render:adapter/run-1") -> dict:
    return {"op": "format.set_explicit", "type": "format.set_explicit",
            "target": "visual",
            "page": "P1", "visual": "cardx",
            "selector": {"page": "P1", "visual": "cardx"},
            "path": list(PROP), "old": old, "value": value,
            "effective": effective, "proof": proof,
            "writes": ["definition/pages/P1/visuals/cardx/visual.json"]}






















# Executor + regression ----------------------------------------------------


def _make_report(root: Path) -> Path:
    report = root / "original.Report"
    pages = report / "definition" / "pages"
    (pages / "P1" / "visuals" / "cardx").mkdir(parents=True)
    (pages.parent / "pages.json").write_text(
        json.dumps({"pageOrder": ["P1"]}), encoding="utf-8")
    (pages.parent / "version.json").write_text(
        json.dumps({"$schema": ("https://developer.microsoft.com/json-schemas/fabric/item/report/"
                                "definition/versionMetadata/1.0.0/schema.json"),
                    "version": "2.0.0"}), encoding="utf-8")
    (pages.parent / "report.json").write_text(
        json.dumps({"$schema": ("https://developer.microsoft.com/json-schemas/fabric/item/report/"
                                "definition/report/3.3.0/schema.json"),
                    "layoutOptimization": "None", "themeCollection": {}}),
        encoding="utf-8")
    (pages / "P1" / "page.json").write_text(
        json.dumps({"displayName": "O", "width": 1280, "height": 720}),
        encoding="utf-8")
    (pages / "P1" / "visuals" / "cardx" / "visual.json").write_text(
        json.dumps(_doc(11)), encoding="utf-8")
    return report






# Synthesis (items 27 + 29) -------------------------------------------------


def _fail_finding(binding: dict) -> dict:
    return {"check": "typography.format_declaration_consistency",
            "status": "fail",
            "detail": {"rule_id": "typography.format_declaration_consistency",
                       "status": "fail",
                       "evidence": {"binding": binding}}}


def test_unset_binding_synthesizes_candidate() -> None:
    result = synthesize_plan([_fail_finding(_unset(11, 11))], {"rules": {}})
    assert len(result["candidates"]) == 1, result["decisions"]
    record = result["candidates"][0]
    assert record["op"] == "format.unset_override"
    assert result["plan"] is not None
    assert validate_plan(result["plan"], "orig", "cand") == []


def test_set_binding_synthesizes_candidate() -> None:
    result = synthesize_plan([_fail_finding(_setter(10, 12, 12))],
                             {"rules": {}})
    assert len(result["candidates"]) == 1, result["decisions"]
    assert result["candidates"][0]["op"] == "format.set_explicit"
    assert result["plan"] is not None


def test_unproven_binding_needs_owner() -> None:
    result = synthesize_plan([_fail_finding(_unset(11, 11, ""))],
                             {"rules": {}})
    assert result["candidates"] == []
    assert result["plan"] is None
    assert any(entry["status"] == "needs_owner_decision"
               and "provenance" in entry["reason"]
               for entry in result["decisions"]), result["decisions"]


def test_mismatched_effective_needs_owner() -> None:
    result = synthesize_plan([_fail_finding(_unset(11, 12))], {"rules": {}})
    assert result["candidates"] == []
    assert any("would change the rendering" in entry["reason"]
               for entry in result["decisions"]), result["decisions"]


def test_unknown_render_evidence_needs_owner() -> None:
    finding = {"check": "typography.format_declaration_consistency",
               "status": "unknown",
               "detail": {"rule_id": "typography.format_declaration_consistency",
                          "status": "unknown",
                          "evidence": {
                              "reason": ("needs_render_evidence: mixed "
                                         "explicit/inherited declarations"),
                              "pending": [{"cohort": COHORT}]}}}
    result = synthesize_plan([finding], {"rules": {}})
    assert result["candidates"] == []
    assert result["plan"] is None
    assert any(entry["status"] == "needs_owner_decision"
               and "inherited default" in entry["reason"]
               for entry in result["decisions"])


