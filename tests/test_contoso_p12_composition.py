"""P12: prove the old visual defects were detectable and candidate removes them."""
from __future__ import annotations

from pathlib import Path

from vqs.design_rules import layout_composition
from vqs.pbir import read_report_files
from vqs.visual.composition import composition_facts


def _policy(folder: Path) -> dict:
    report = folder / "Contoso Retail.Report"
    return layout_composition(composition_facts(read_report_files(report)),
                              kpi_row_height_15_percent=True)










def test_unproven_input_stays_unknown():
    assert layout_composition(None)["status"] == "unknown"
    assert layout_composition([{"page": "x", "visuals": [],
                                "height": None, "width": 1280}])["status"] == "unknown"
