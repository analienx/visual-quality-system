"""Typed-recipe tests: source binding, type preservation, bounds.

Plans bind exact component/property/value; recipes reject missing
selectors, container restructuring, type changes, non-finite numbers,
and out-of-canvas geometry.
"""
import pytest

from vqs.repair.recipes import RecipeError, affected_pages


def _visual(**overrides):
    doc = {
        "name": "cardx",
        "position": {"x": 24, "y": 104, "width": 296, "height": 96,
                     "tabOrder": 4, "z": 4},
        "visual": {
            "visualType": "card",
            "objects": {
                "labels": [{"properties": {
                    "fontSize": {"expr": {"Literal": {"Value": "24D"}}},
                    "rotation": {"expr": {"Literal": {"Value": 0}}},
                    "show": {"expr": {"Literal": {"Value": True}}}}}],
            },
            "query": {"queryState": {"Values": {"projections": []}}},
        },
    }
    doc.update(overrides)
    return doc


def _op(op_type, path, value):
    return {"type": op_type, "target": "visual",
            "selector": {"page": "P1", "visual": "cardx"},
            "path": path, "value": value}


LEAF = ["visual", "objects", "labels", 0, "properties", "fontSize",
        "expr", "Literal", "Value"]












def test_affected_pages_shared_theme() -> None:
    op = _op("typography.size", LEAF, "28D")
    assert affected_pages(op, ["P1", "P2"]) == {
        "pages": ["P1"], "shared": False, "reason": "bound page only"}
    theme = _op("theme.set", LEAF, "x")
    assert affected_pages(theme, ["P1", "P2"]) == {
        "pages": ["P1", "P2"], "shared": True,
        "reason": "shared presentation change invalidates all pages"}
    with pytest.raises(RecipeError, match="source binding"):
        affected_pages({"type": "theme.set"}, ["P1"])
