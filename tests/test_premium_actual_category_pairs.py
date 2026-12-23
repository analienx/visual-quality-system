"""Source-level assigned category colors: exact names, rendered-theme IDs, hard failures."""
from __future__ import annotations

from pathlib import Path

import pytest

from vqs.theme import load_palette

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "examples/contoso-retail/Contoso Retail.Report"








@pytest.mark.parametrize("mode", ("light", "dark"))
def test_brand_inspired_primary_color_roles_remain_recognizable(
        mode: str) -> None:
    organic = load_palette(mode, None, "organic-palette")
    sunny = load_palette(mode, None, "sunny-palette")
    assert organic["dataColors"][0] in {"#1B4298", "#F47A9A"}
    assert sunny["dataColors"][0] in {"#B65B0A", "#F7941E"}
    # Organic retains blue/pink/green/sky-blue vocabulary; Sunny's
    # orange and complementary neutrals remain separate from analytics colors.
    assert organic["dataColors"][1] != organic["dataColors"][2]
    assert sunny["dataColors"][1] != sunny["dataColors"][2]










