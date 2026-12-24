"""P0-U1: deterministic safe plan synthesis for source-provable findings.

End-to-end through the sealed review run (review -> propose) for
geometry findings, plus direct contract tests for explicit leaf
bindings, duplicates, unknown checks, the CLI --out path, and the MCP
facts parameter. Stale facts block; ambiguous findings need the owner.
"""
from pathlib import Path

from vqs.pipeline import review_report
from vqs.repair.allowlist import validate_plan
from vqs.repair.synthesize import synthesize_plan


def _facts(members, canvas=(1280, 720)):
    """Measured-facts shape the emitter produces for layout rules."""
    visuals = [{"page": "P1", "visual": name, "bound": True,
                "x": x, "y": y, "width": width, "height": height,
                "z": float(index)}
               for index, (name, x, y, width, height) in enumerate(members)]
    pages = [{"page": "P1", "width": canvas[0], "height": canvas[1],
              "visuals": [{"visual": name, "x": x, "y": y,
                           "width": width, "height": height}
                          for name, x, y, width, height in members]}]
    return {"rules": {"layout.no_visual_overlap": {"visuals": visuals},
                      "layout.visuals_within_page": {"pages": pages}}}


def _review(tmp_path: Path, facts: dict, run_id: str) -> str:
    runs = str(tmp_path / "runs")
    reviewed = review_report(facts, {"design_profile": {"policies": {
            "peer_typography_consistency": True}}})
    assert reviewed["run_dir"] is not None
    return runs


def _decisions_with(envelope: dict, text: str) -> list[dict]:
    return [item for item in envelope["decisions"] if text in item["reason"]]


# Small movable overlap -------------------------------------------------


















# Explicit leaf bindings (forward contract for proven old/new) -----------


_LEAF_PATH = ["visual", "objects", "categoryAxis", 0, "properties",
              "precision", "expr", "Literal", "Value"]


def _leaf_finding(new: str) -> dict:
    return {"check": "axis.tick_format", "status": "fail",
            "detail": {"rule_id": "axis.tick_format", "status": "fail",
                       "evidence": {"binding": {
                           "op": "axis.precision", "page": "P1",
                           "visual": "v1", "path": _LEAF_PATH,
                           "old": "1", "new": new}}}}


def test_leaf_explicit_binding_synthesizes() -> None:
    """Proven old/new precision literals become a typed candidate."""
    result = synthesize_plan([_leaf_finding("2")], {"rules": {}})
    assert len(result["candidates"]) == 1
    record = result["candidates"][0]
    assert (record["old"], record["new"]) == ("1", "2")
    assert record["confidence"] == "medium"
    assert record["safety"] == "leaf-type-preserving"
    assert record["affected_pages"] == ["P1"]
    assert result["plan"] is not None
    assert validate_plan(result["plan"], "orig", "cand") == []


def test_duplicate_target_edits_need_owner() -> None:
    """Two values for one path arbitrate; no plan is emitted."""
    result = synthesize_plan([_leaf_finding("2"), _leaf_finding("3")],
                             {"rules": {}})
    assert result["candidates"] == []
    assert result["plan"] is None
    held = [item for item in result["decisions"]
            if "duplicate target edits" in item["reason"]]
    assert len(held) == 1
    assert held[0]["status"] == "needs_owner_decision"


def test_unknown_checks_stay_unsupported() -> None:
    """Semantic/coverage findings are never guessed into candidates."""
    findings = [
        {"check": "chart.future_rule", "status": "fail", "detail": {}},
        {"check": "coverage:visual_geometry_unproven", "status": "blocked",
         "detail": {"rule": "visual_geometry_unproven"}}]
    result = synthesize_plan(findings, {"rules": {}})
    assert result["candidates"] == []
    assert result["plan"] is None
    by_check = {item["check"]: item["status"]
                for item in result["decisions"]}
    assert by_check["chart.future_rule"] == "needs_owner_decision"
    assert by_check["coverage:visual_geometry_unproven"] == "unsupported"


# CLI --out and MCP facts plumbing ----------------------------------------






