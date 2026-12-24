"""Typed initial repair recipes (WP-09, §E).

Each allowlisted operation binds an exact component (page/visual
selector), property path, value, precondition, and affected pages before
anything is written. Scalar replacements are type-preserving: the new
value must share the existing value's JSON type, so a repair can never
silently change a string encoding into a number or reshape a container.
Only sort.set may introduce a container, and only chart.replace (via a
vetted template) may change a visual's type.
"""
from __future__ import annotations

import re
from typing import Any

# R20/D13/S17: semanticQuery QueryLiteralExpression.Value is a string,
# so PBIR precisions read as "0"-"15"; canonical form has no
# padding/sign and raw JSON numbers are rejected, never written.
_PRECISION_STR_RE = re.compile(r"(1[0-5]|[0-9])")


def is_precision_str(value: Any) -> bool:
    """Canonical 0-15 precision literal check shared by both gates.

    T12: validate-plan and bind agree exactly — a string '0'-'15'
    with no padding, sign, or non-ASCII digits; raw JSON numbers
    and bools are never legal literals.
    """
    return (isinstance(value, str)
            and _PRECISION_STR_RE.fullmatch(value) is not None)



LEAF_OPS = frozenset({"typography.size", "axis.tick_format", "axis.title",
                      "axis.precision", "label.format", "theme.set",
                      "palette.assign", "container.padding.set"})
# U7: narrow typography declaration ops. Cohorts only track font/text
# sizes, so these recipes address exactly those terminals, and only
# with a proved effective value plus named provenance — declaration
# text alone never authorizes an edit.
FORMAT_OPS = frozenset({"format.unset_override", "format.set_explicit",
                        "format.declare_explicit"})
# Owner-decision authority marker. format.declare_explicit adds a size
# that the visual currently inherits, which changes the rendering on
# purpose; only a sealed owner decision may authorize that.
OWNER_DECISION_PROOF = "owner-decision:"

# F02: cosmetic recipes may only replace literal scalar leaves.
_LEAF_BANNED_SEGMENTS = frozenset({
    "selector", "Conditional", "conditional", "queryRef",
    "filter", "filters", "query", "Measure",
})

# F02: per-op terminal properties (the name right after
# "properties"). label.format has no closed property set; it is
# scoped to the labels formatting object instead (see below).
_LEAF_TERMINALS = {
    "typography.size": frozenset({"fontSize"}),
    "axis.title": frozenset({"title"}),
    "axis.precision": frozenset({"precision"}),
    "axis.tick_format": frozenset({"labelPrecision"}),
    "palette.assign": frozenset({"color"}),
    "theme.set": frozenset({"show"}),
    "format.set_explicit": frozenset({"fontSize", "textSize"}),
}

PADDING_SIDES = ("top", "right", "bottom", "left")
_PADDING_LITERAL = re.compile(r"(?:0|[1-9][0-9]?)D\Z")


def padding_literal(value: Any) -> int | None:
    """Canonical integer PBIR double, limited to a conservative 0..64px."""
    if isinstance(value, str) and _PADDING_LITERAL.fullmatch(value):
        amount = int(value[:-1])
        if amount <= 64:
            return amount
    return None






# Terminals the declaration ops may address (cohort-tracked properties).
_FORMAT_TERMINALS = frozenset({"fontSize", "textSize"})


def validate_leaf_path(op_type: str, path: list) -> None:
    """Enforce the recipe-specific schema path for a leaf op.

    Banned semantic segments (selectors, conditionals, references,
    filters, query scope) are rejected everywhere; the tail must be
    a literal-expr chain [..., "properties", PROP, "expr", "Literal",
    "Value"]; PROP must be a terminal of this recipe (label.format
    instead requires the labels formatting object). Shared by bind
    and regress declaration checks so the two cannot drift.
    """
    if op_type == "container.padding.set":
        if (not isinstance(path, list) or len(path) != 9
                or path[:3] != ["visual", "visualContainerObjects", "padding"]
                or type(path[3]) is not int or path[3] != 0
                or path[4] != "properties" or path[5] not in PADDING_SIDES
                or path[6:] != ["expr", "Literal", "Value"]):
            raise RecipeError("container.padding.set: exact default container padding leaf required")
        return
    for step in path:
        if step in _LEAF_BANNED_SEGMENTS:
            raise RecipeError(
                f"{op_type}: path segment {step!r} is not settable "
                "by a cosmetic recipe")
    try:
        anchor = path.index("properties")
    except ValueError:
        anchor = -1
    tail = path[anchor + 1:] if anchor >= 0 else []
    if len(tail) != 4 or tail[1:] != ["expr", "Literal", "Value"]:
        raise RecipeError(
            f"{op_type}: path must be a literal-expr leaf")
    if op_type == "label.format":
        if len(path) < 5 or path[1] != "objects" or path[2] != "labels":
            raise RecipeError(
                "label.format: recipe is scoped to the labels "
                f"formatting object, not {path!r}")
        return
    terminals = _LEAF_TERMINALS.get(op_type)
    if terminals is not None and tail[0] not in terminals:
        raise RecipeError(
            f"{op_type}: property {tail[0]!r} is outside this recipe "
            f"(terminal: {sorted(terminals)})")


class RecipeError(ValueError):
    """An operation is not a well-formed typed recipe application."""


def _require_selector(op: dict) -> tuple[str, str]:
    selector = op.get("selector")
    if not isinstance(selector, dict):
        raise RecipeError("op lacks source binding: selector {page, visual}")
    page, visual = selector.get("page"), selector.get("visual")
    if (not isinstance(page, str) or not page
            or not isinstance(visual, str) or not visual):
        raise RecipeError("op lacks source binding: selector {page, visual}")
    return page, visual














def validate_format_path(op_type: str, path: Any) -> list:
    """Enforce the declaration-op schema path (public for synthesize).

    A format op addresses one properties entry (``[..., "properties",
    PROP]`` with PROP a cohort-tracked terminal); the literal-expr tail
    is walked by bind, never caller-supplied. Shared by bind and plan
    synthesis so the two cannot drift.
    """
    if (not isinstance(path, list) or len(path) < 4
            or path[0] != "visual"
            or path[1] not in ("objects", "visualContainerObjects")):
        raise RecipeError(
            f"{op_type}: path must address visual.objects* or "
            f"visual.visualContainerObjects*, not {path!r}")
    for step in path:
        if step in _LEAF_BANNED_SEGMENTS:
            raise RecipeError(
                f"{op_type}: path segment {step!r} is not settable "
                "by a cosmetic recipe")
    try:
        anchor = path.index("properties")
    except ValueError:
        raise RecipeError(
            f"{op_type}: path must address a properties entry") from None
    tail = path[anchor + 1:]
    prop = tail[0] if len(tail) == 1 else None
    if prop not in _FORMAT_TERMINALS:
        raise RecipeError(
            f"{op_type}: property {prop!r} is outside this recipe "
            "(terminal: ['fontSize', 'textSize'])")
    return list(path)


































def affected_pages(op: dict, all_page_ids: list[str]) -> dict:
    """Pages invalidated by one op; theme/palette ops invalidate everything.

    Shared presentation properties may affect every page, so those ops
    conservatively require a full rerender; all other typed ops affect
    only their bound page.
    """
    page, _ = _require_selector(op)
    if op.get("type") in ("theme.set", "palette.assign"):
        return {"pages": list(all_page_ids), "shared": True,
                "reason": "shared presentation change invalidates all pages"}
    return {"pages": [page], "shared": False, "reason": "bound page only"}
