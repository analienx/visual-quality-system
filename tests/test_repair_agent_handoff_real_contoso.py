"""Real fictional Contoso AI repair triage must be safe and actionable."""
from __future__ import annotations

from pathlib import Path

REPORT = (Path(__file__).resolve().parents[1] / "examples" /
          "contoso-retail" / "Contoso Retail.Report")




def test_multiple_same_check_findings_never_suppress_fallback_decision():
    from vqs.repair.synthesize import synthesize_plan

    findings = [
        {"check": "typography.format_declaration_consistency",
         "status": "fail", "detail": {"evidence": {
             "conflicts": [{"cohort": "table/grid.textSize"}],
             "pending": []}}},
        {"check": "typography.format_declaration_consistency",
         "status": "fail", "detail": {"evidence": {
             "conflicts": [], "pending": []}}},
    ]
    result = synthesize_plan(findings, {"rules": {}})
    assert result["plan"] is None
    assert result["candidates"] == []
    assert len(result["decisions"]) == 2
    assert "diverge" in result["decisions"][0]["reason"]
    assert "no proved effective format" in result["decisions"][1]["reason"]


