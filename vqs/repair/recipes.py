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

import math
import re
from typing import Any

_SIZE_RE = re.compile(r"(\d{1,3})D")
_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}")
_BAD_CONTROLS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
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


def _check_precision(op_type: str, value: Any, side: str) -> None:
    """Validate one axis.precision operand (old or new).

    R20/D13/S17: semanticQuery QueryLiteralExpression.Value is a
    string, so PBIR precisions read as "0"-"15" with no
    padding/sign; raw JSON numbers are never legal literals and
    must block, never be written.
    """
    if is_precision_str(value):
        return
    raise RecipeError(f"{op_type}: {side} precision must be "
                      f"string '0'-'15', not {value!r}")

LEAF_OPS = frozenset({"typography.size", "axis.tick_format", "axis.title",
                      "axis.precision", "label.format", "theme.set",
                      "palette.assign", "container.padding.set"})
GEOMETRY_OPS = frozenset({"chart.resize", "spacing.adjust"})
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

# Only native visuals with predictable container semantics. Unknown/custom
# types are not inferred from their name or a generic chart role.
PADDING_NATIVE_TYPES = frozenset({
    "card", "cardvisual", "multirowcard", "kpi", "newcard", "slicer",
    "clusteredcolumnchart", "clusteredbarchart", "columnchart", "barchart",
    "linechart", "areachart", "stackedcolumnchart", "stackedbarchart",
    "tableex", "table", "matrix", "pivottable",
})
PADDING_SIDES = ("top", "right", "bottom", "left")
_PADDING_LITERAL = re.compile(r"(?:0|[1-9][0-9]?)D\Z")


def padding_literal(value: Any) -> int | None:
    """Canonical integer PBIR double, limited to a conservative 0..64px."""
    if isinstance(value, str) and _PADDING_LITERAL.fullmatch(value):
        amount = int(value[:-1])
        if amount <= 64:
            return amount
    return None


def padding_values(visual_doc: dict) -> dict[str, int] | None:
    """Four explicit, unscoped, native container declarations or unknown."""
    if (not isinstance(visual_doc, dict) or visual_doc.get("isHidden") is True
            or visual_doc.get("parentGroupName") is not None
            or "visualGroup" in visual_doc):
        return None
    visual = visual_doc.get("visual")
    if not isinstance(visual, dict):
        return None
    if str(visual.get("visualType", "")).casefold() not in PADDING_NATIVE_TYPES:
        return None
    from ..visual.composition import _default_literal_slot

    vco = visual.get("visualContainerObjects")
    result = {}
    for side in PADDING_SIDES:
        slot = _default_literal_slot(vco, "padding", side)
        value = padding_literal(slot["expr"]["Literal"]["Value"]) if slot else None
        if value is None:
            return None
        result[side] = value
    return result


def padding_content_safe(position: Any, values: dict[str, int]) -> bool:
    """Conservative source-only inner-space bound; not actual plot geometry."""
    if not isinstance(position, dict):
        return False
    for axis, sides, minimum in (
        ("width", ("left", "right"), 40), ("height", ("top", "bottom"), 24),
    ):
        size = position.get(axis)
        if type(size) not in (int, float) or not math.isfinite(size) or size <= 0:
            return False
        consumed = sum(values[s] for s in sides)
        if consumed > size * .35 or size - consumed < minimum:
            return False
    return True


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


def _walk(doc: Any, path: list) -> Any:
    node = doc
    for step in path:
        if isinstance(node, dict) and step in node or (isinstance(node, list) and isinstance(step, int)
                and 0 <= step < len(node)):
            node = node[step]
        else:
            raise RecipeError(f"precondition failed: path {path!r} missing")
    return node


def _check_string(op_type: str, value: str) -> None:
    if not value or len(value) > 500 or _BAD_CONTROLS_RE.search(value):
        raise RecipeError(f"{op_type}: string value rejected "
                          "(empty, too long, or control characters)")
    if op_type == "typography.size":
        match = _SIZE_RE.fullmatch(value)
        if match is None or not 6 <= int(match.group(1)) <= 96:
            raise RecipeError("typography.size: value must look like 'ND' "
                              f"(6D-96D), not {value!r}")
    if op_type == "palette.assign" and _COLOR_RE.fullmatch(value) is None:
        raise RecipeError(f"palette.assign: value must be #RRGGBB, "
                          f"not {value!r}")
    if op_type == "axis.precision":
        _check_precision(op_type, value, "new")


def _check_number(op_type: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecipeError(f"{op_type}: numeric value required")
    if not math.isfinite(value):
        raise RecipeError(f"{op_type}: non-finite number rejected")
    if op_type == "axis.precision" and (
            isinstance(value, float) or not 0 <= value <= 15):
        raise RecipeError("axis.precision: integer 0-15 required")


def _same_json_type(old: Any, new: Any) -> bool:
    if isinstance(old, bool) or isinstance(new, bool):
        return isinstance(old, bool) and isinstance(new, bool)
    return type(old) is type(new) or (
        isinstance(old, (int, float)) and isinstance(new, (int, float)))


def _bound_terminal(path: list) -> str | None:
    """Terminal property after "properties", or None when not a leaf tail.

    T12: precision validation keys on this bound property, never on
    the op alias that addressed it.
    """
    if "properties" not in path:
        return None
    tail = path[path.index("properties") + 1:]
    if len(tail) == 4 and tail[1:] == ["expr", "Literal", "Value"]:
        return tail[0] if isinstance(tail[0], str) else None
    return None


def bind_leaf(op: dict, visual_doc: dict) -> dict:
    """Bind a scalar property replacement; old and new share a JSON type."""
    op_type = str(op.get("type", ""))
    page, visual = _require_selector(op)
    path = op.get("path")
    if (not isinstance(path, list) or len(path) < 2
            or path[0] != "visual" or path[1] not in (
                "objects", "visualContainerObjects")):
        raise RecipeError(f"{op_type}: path must address visual.objects* "
                          f"or visual.visualContainerObjects*, not {path!r}")
    if op_type == "container.padding.set":
        validate_leaf_path(op_type, path)
        values = padding_values(visual_doc)
        old_pad, new_pad = padding_literal(op.get("old")), padding_literal(op.get("value"))
        if values is None or old_pad is None or new_pad is None or old_pad == new_pad:
            raise RecipeError("container.padding.set: explicit canonical old/new padding and native default group required")
        if values[path[5]] != old_pad:
            raise RecipeError("container.padding.set: stale padding precondition")
        values[path[5]] = new_pad
        if not padding_content_safe(visual_doc.get("position"), values):
            raise RecipeError("container.padding.set: insufficient remaining content space")
    old = _walk(visual_doc, path)
    if old is None or isinstance(old, (dict, list)):
        raise RecipeError(f"{op_type}: path {path!r} is not a scalar leaf")
    if "old" in op and (not _same_json_type(old, op["old"])
                         or old != op["old"]):
        raise RecipeError(
            f"{op_type}: precondition failed: live leaf {old!r} "
            f"differs from measured old {op['old']!r}")
    new = op.get("value", None if "value" in op else ...)
    if new is ...:
        raise RecipeError(f"{op_type}: missing value")
    if not _same_json_type(old, new):
        raise RecipeError(f"{op_type}: value type {type(new).__name__} "
                          f"would replace {type(old).__name__}")
    if isinstance(new, str):
        _check_string(op_type, new)
    elif isinstance(new, (int, float)) and not isinstance(new, bool):
        if not math.isfinite(new):
            raise RecipeError(f"{op_type}: non-finite number rejected")
        if op_type == "axis.precision":
            _check_number(op_type, new)
    elif not isinstance(new, bool):
        raise RecipeError(f"{op_type}: value type {type(new).__name__} "
                          f"would replace {type(old).__name__}")
    if _bound_terminal(path) in ("precision", "labelPrecision"):
        _check_precision(op_type, old, "old")
        _check_precision(op_type, new, "new")
    validate_leaf_path(op_type, path)
    return {"page": page, "visual": visual, "path": list(path),
            "old": old, "new": new}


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


def _check_format_literal(op_type: str, value: Any, side: str) -> None:
    """A settable format literal is a string or number, never bool/None."""
    if isinstance(value, bool) or value is None:
        raise RecipeError(
            f"{op_type}: {side} must be a string or number literal, "
            f"not {value!r}")
    if isinstance(value, str):
        if (not value or len(value) > 500
                or _BAD_CONTROLS_RE.search(value)):
            raise RecipeError(
                f"{op_type}: {side} string value rejected "
                "(empty, too long, or control characters)")
    elif isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise RecipeError(
                f"{op_type}: {side} non-finite number rejected")
    else:
        raise RecipeError(
            f"{op_type}: {side} type {type(value).__name__} "
            "is not a format literal")


def _require_proof(op: dict, op_type: str) -> str:
    """Named render-adapter evidence authorizing a declaration edit."""
    proof = op.get("proof")
    if not isinstance(proof, str) or not proof.strip():
        raise RecipeError(
            f"{op_type}: proven provenance required: proof must name "
            "the render-adapter evidence; declaration text alone "
            "proves nothing")
    return proof


def _bind_format_common(op: dict) -> tuple[str, str, str, list, str]:
    """Selector, property path, and proof shared by the format ops."""
    op_type = str(op.get("type", ""))
    page, visual = _require_selector(op)
    path = validate_format_path(op_type, op.get("path"))
    return op_type, page, visual, path, _require_proof(op, op_type)


def _live_format_literal(visual_doc: dict, path: list) -> Any:
    """Current literal at property-path + expr/Literal/Value."""
    return _walk(visual_doc, [*path, "expr", "Literal", "Value"])


def _check_format_precondition(op_type: str, live: Any, old: Any) -> None:
    if (isinstance(live, (dict, list)) or not _same_json_type(live, old)
            or live != old):
        raise RecipeError(
            f"{op_type}: precondition failed: live value {live!r} "
            f"is not the bound old {old!r}")


def bind_format_unset(op: dict, visual_doc: dict) -> dict:
    """Bind removing a redundant explicit override.

    Safe only when the proved effective value equals the declared
    override: unsetting then keeps the rendering identical and only
    cleans the declaration. The executor deletes the property entry.
    """
    op_type, page, visual, path, proof = _bind_format_common(op)
    old = op.get("old", None if "old" in op else ...)
    effective = op.get("effective", None if "effective" in op else ...)
    if old is ...:
        raise RecipeError(
            f"{op_type}: missing old (the declared override literal)")
    if effective is ...:
        raise RecipeError(
            f"{op_type}: missing effective (the proved effective value)")
    _check_format_literal(op_type, old, "old")
    _check_format_literal(op_type, effective, "effective")
    if not _same_json_type(old, effective) or old != effective:
        raise RecipeError(
            f"{op_type}: effective must equal the declared override; "
            "unsetting would change the rendering")
    _check_format_precondition(
        op_type, _live_format_literal(visual_doc, path), old)
    return {"page": page, "visual": visual, "path": path,
            "old": old, "effective": effective, "proof": proof}


def bind_format_set(op: dict, visual_doc: dict) -> dict:
    """Bind setting an explicit value equal to a proved desired effective.

    The new literal must equal the proved desired effective value —
    defaults are never guessed. The binding addresses the full leaf so
    the executor, allowlist, and regression confinement treat it like
    any leaf replacement.
    """
    op_type, page, visual, path, proof = _bind_format_common(op)
    old = op.get("old", None if "old" in op else ...)
    value = op.get("value", None if "value" in op else ...)
    effective = op.get("effective", None if "effective" in op else ...)
    if old is ...:
        raise RecipeError(
            f"{op_type}: missing old (the current declared literal)")
    if value is ...:
        raise RecipeError(f"{op_type}: missing value")
    if effective is ...:
        raise RecipeError(
            f"{op_type}: missing effective (the proved desired value)")
    _check_format_literal(op_type, old, "old")
    _check_format_literal(op_type, value, "new")
    _check_format_literal(op_type, effective, "effective")
    if not _same_json_type(value, effective) or value != effective:
        raise RecipeError(
            f"{op_type}: value must equal the proved desired effective "
            "value; defaults are never guessed")
    if _same_json_type(old, value) and old == value:
        raise RecipeError(
            f"{op_type}: already explicit: old already equals "
            "the proved value")
    _check_format_precondition(
        op_type, _live_format_literal(visual_doc, path), old)
    leaf = [*path, "expr", "Literal", "Value"]
    validate_leaf_path(op_type, leaf)
    return {"page": page, "visual": visual, "path": leaf,
            "old": old, "new": value, "effective": effective,
            "proof": proof}


def bind_format_declare(op: dict, visual_doc: dict) -> dict:
    """Bind adding an explicit cohort size where the visual inherits one.

    Owner-decision only: the proof must be a sealed ``owner-decision:``
    reference, the target properties entry must already exist without a
    selector, and the property must be absent (old is None). The
    executor writes ``{"expr": {"Literal": {"Value": value}}}``; regress
    confinement declares exactly that new property entry.
    """
    op_type, page, visual, path, proof = _bind_format_common(op)
    if not proof.startswith(OWNER_DECISION_PROOF):
        raise RecipeError(
            f"{op_type}: only a sealed owner decision may add an explicit "
            "declaration; render evidence alone never invents one")
    if op.get("old", None) is not None:
        raise RecipeError(f"{op_type}: old must be null (property absent)")
    value = op.get("value", None if "value" in op else ...)
    effective = op.get("effective", None if "effective" in op else ...)
    if value is ... or effective is ...:
        raise RecipeError(f"{op_type}: value and effective are required")
    _check_format_literal(op_type, value, "new")
    _check_format_literal(op_type, effective, "effective")
    if not _same_json_type(value, effective) or value != effective:
        raise RecipeError(
            f"{op_type}: value must equal the owner-chosen effective value")
    parent = _walk(visual_doc, path[:-1])
    entry = _walk(visual_doc, path[:-2])
    if not isinstance(parent, dict) or not isinstance(entry, dict):
        raise RecipeError(
            f"{op_type}: precondition failed: properties entry missing")
    if "selector" in entry:
        raise RecipeError(
            f"{op_type}: selector-scoped entries are never extended")
    if path[-1] in parent:
        raise RecipeError(
            f"{op_type}: precondition failed: {path[-1]!r} is already "
            "declared; use format.set_explicit")
    return {"page": page, "visual": visual, "path": list(path),
            "old": None, "new": {"expr": {"Literal": {"Value": value}}},
            "effective": effective, "proof": proof}


def bind_geometry(op: dict, visual_doc: dict,
                  canvas: tuple[int, int]) -> dict:
    """Bind a position change; the result must stay finite and in-canvas."""
    op_type = str(op.get("type", ""))
    page, visual = _require_selector(op)
    path = op.get("path")
    want = ("width", "height") if op_type == "chart.resize" else ("x", "y")
    if not isinstance(path, list) or len(path) != 2 or path[0] != "position" \
            or path[1] not in want:
        raise RecipeError(f"{op_type}: path must be ['position', "
                          f"{'/'.join(want)}], not {path!r}")
    position = visual_doc.get("position")
    if not isinstance(position, dict):
        raise RecipeError(f"{op_type}: visual has no position object")
    old = position.get(path[1])
    if (not isinstance(old, (int, float)) or isinstance(old, bool)
            or not math.isfinite(old)):
        raise RecipeError(f"{op_type}: existing {path[1]} is not finite")
    # A synthesized, source-bound reflow supplies the measured old scalar.
    # Refuse a stale plan instead of silently rebasing geometry on a changed
    # report.  Legacy owner-authored plans without an old pin keep their
    # existing behavior and are still guarded by candidate source identity.
    if "old" in op and (not _same_json_type(old, op["old"])
                         or old != op["old"]):
        raise RecipeError(
            f"{op_type}: precondition failed: live {path[1]}={old!r} "
            f"differs from measured old {op['old']!r}")
    new = op.get("value", None if "value" in op else ...)
    if (new is ... or isinstance(new, bool)
            or not isinstance(new, (int, float)) or not math.isfinite(new)):
        raise RecipeError(f"{op_type}: finite numeric value required")
    merged = dict(position)
    merged[path[1]] = new
    coords = {}
    for key in ("x", "y", "width", "height"):
        value = merged.get(key)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            raise RecipeError(f"{op_type}: position lacks finite x/y/w/h")
        coords[key] = value
    x, y, width, height = (coords["x"], coords["y"], coords["width"],
                           coords["height"])
    if min(x, y) < 0 or min(width, height) <= 0:
        raise RecipeError(f"{op_type}: position must stay non-negative "
                          "with positive size")
    if x + width > canvas[0] or y + height > canvas[1]:
        raise RecipeError(f"{op_type}: visual would leave the canvas")
    return {"page": page, "visual": visual, "path": list(path),
            "old": old, "new": new}


def _finite_deep(value: Any, depth: int = 0) -> None:
    if depth > 6:
        raise RecipeError("sort.set: value nests too deep")
    if isinstance(value, float) and not math.isfinite(value):
        raise RecipeError("sort.set: non-finite number rejected")
    if isinstance(value, dict):
        if len(value) > 50:
            raise RecipeError("sort.set: value object too large")
        for entry in value.values():
            _finite_deep(entry, depth + 1)
    elif isinstance(value, list):
        if len(value) > 200:
            raise RecipeError("sort.set: value array too large")
        for entry in value:
            _finite_deep(entry, depth + 1)


def _check_sort_shape(value: dict) -> None:
    """Pin the sortDefinition envelope (PBIR visual.json query sorts).

    A sort definition is an object with a non-empty "sort" array of
    {field, direction} entries plus an optional "isDefaultSort" flag.
    Deep field shapes stay opaque offline, but the envelope is fixed —
    arbitrary dicts are not sorts.
    """
    if set(value) - {"sort", "isDefaultSort"}:
        raise RecipeError("sort.set: sortDefinition allows only "
                          "'sort' and 'isDefaultSort' keys")
    entries = value.get("sort")
    if not isinstance(entries, list) or not entries:
        raise RecipeError("sort.set: sortDefinition needs a non-empty "
                          "'sort' array")
    for entry in entries:
        if not isinstance(entry, dict):
            raise RecipeError("sort.set: sort entries must be objects")
        direction = entry.get("direction")
        if isinstance(direction, bool) or not isinstance(direction, int):
            raise RecipeError("sort.set: sort entry needs an integer "
                              "'direction'")
        if not isinstance(entry.get("field"), dict):
            raise RecipeError("sort.set: sort entry needs a 'field' object")
    default = value.get("isDefaultSort")
    if default is not None and not isinstance(default, bool):
        raise RecipeError("sort.set: 'isDefaultSort' must be a boolean")


def bind_sort(op: dict, visual_doc: dict) -> dict:
    """Bind a sortDefinition replacement (the one allowed container write)."""
    page, visual = _require_selector(op)
    path = op.get("path")
    if path != ["visual", "query", "sortDefinition"]:
        raise RecipeError("sort.set: path must be "
                          "['visual', 'query', 'sortDefinition']")
    query = visual_doc.get("visual", {}).get("query")
    if not isinstance(query, dict):
        raise RecipeError("sort.set: visual has no query to sort")
    new = op.get("value", None if "value" in op else ...)
    if new is ... or not isinstance(new, dict):
        raise RecipeError("sort.set: value must be a JSON object")
    _check_sort_shape(new)
    _finite_deep(new)
    return {"page": page, "visual": visual, "path": list(path),
            "old": query.get("sortDefinition"), "new": new}


def bind_replace(op: dict) -> dict:
    """Bind a chart.replace to its vetted template reference (shape only).

    Template resolution, binding verification, and the identical-intent
    gate happen in the executor; this only proves the reference shape.
    """
    page, visual = _require_selector(op)
    template = op.get("template")
    if not isinstance(template, dict):
        raise RecipeError("chart.replace: template {name, version} required")
    name, version = template.get("name"), template.get("version")
    if (not isinstance(name, str) or not name
            or not isinstance(version, str) or not version):
        raise RecipeError("chart.replace: template {name, version} required")
    return {"page": page, "visual": visual, "template": name,
            "version": version}


def bind_card_category_label_hide(op: dict, visual_doc: dict) -> dict:
    """One native, metadata-proved cosmetic insert for a redundant card label.

    The categorical label must be currently *undeclared*, the report must
    already have a visible title, and only the literal false value can be
    inserted. No query/field/metric or other styling is rewritten. This
    deliberately cannot be an automatic generic fix without pixel review.
    """
    page, visual = _require_selector(op)
    path = ["visual", "objects", "categoryLabels"]
    if op.get("path") != path or op.get("value") is not False:
        raise RecipeError(
            "card.category_label.hide: only categoryLabels show=false "
            "insertion is supported")
    model = visual_doc.get("visual", {})
    if not isinstance(model, dict) or model.get("visualType") != "card":
        raise RecipeError("card.category_label.hide: a native card is required")
    objects = model.get("objects")
    if not isinstance(objects, dict) or "categoryLabels" in objects:
        raise RecipeError(
            "card.category_label.hide: categoryLabels must be undeclared")
    vco = model.get("visualContainerObjects", {})
    title = vco.get("title") if isinstance(vco, dict) else None
    if (not isinstance(title, list) or not title
            or not isinstance(title[0], dict)
            or not isinstance(title[0].get("properties"), dict)
            or title[0]["properties"].get("show", {}).get("expr", {})
            .get("Literal", {}).get("Value") != "true"
            or "text" not in title[0]["properties"]):
        raise RecipeError(
            "card.category_label.hide: existing displayed card title required")
    return {
        "page": page, "visual": visual, "path": path, "old": None,
        "new": [{"properties": {
            "show": {"expr": {"Literal": {"Value": "false"}}}}}],
    }


def bind_textbox_padding_compact(op: dict, visual_doc: dict) -> dict:
    """Exact, native-textbox 32px-height padding insertion, no geometry edit.

    Based on official Power BI VCO padding metadata. This deliberately
    supports one measured pattern rather than guessing font metrics or
    silently changing all textboxes. A fresh Desktop render is still required
    before any candidate can be accepted.
    """
    page, visual = _require_selector(op)
    path = ["visual", "visualContainerObjects", "padding"]
    if (op.get("path") != path or type(op.get("value")) is not int
            or op["value"] != 2
            or op.get("expected_height") != 32
            or op.get("expected_font_size") != "12px"):
        raise RecipeError("textbox.padding.compact: only proved 32px/12px/"
                          "2px native textbox padding insertion supported")
    position = visual_doc.get("position")
    if not isinstance(position, dict) or position.get("height") != 32:
        raise RecipeError("textbox.padding.compact: textbox height drift")
    model = visual_doc.get("visual")
    if not isinstance(model, dict) or model.get("visualType") != "textbox":
        raise RecipeError("textbox.padding.compact: native textbox required")
    objs = model.get("objects")
    gen = objs.get("general") if isinstance(objs, dict) else None
    if not isinstance(gen, list) or len(gen) != 1 or not isinstance(gen[0], dict):
        raise RecipeError("textbox.padding.compact: expected simple text container")
    props = gen[0].get("properties")
    if not isinstance(props, dict):
        raise RecipeError("textbox.padding.compact: textbox properties missing")
    paragraphs = props.get("paragraphs")
    if not isinstance(paragraphs, list) or len(paragraphs) != 1:
        raise RecipeError("textbox.padding.compact: only one simple paragraph supported")
    text_runs = paragraphs[0].get("textRuns") if isinstance(paragraphs[0], dict) else None
    if not isinstance(text_runs, list) or len(text_runs) != 1:
        raise RecipeError("textbox.padding.compact: only one text run supported")
    run = text_runs[0]
    if (not isinstance(run, dict) or not isinstance(run.get("value"), str)
            or not run["value"] or not isinstance(run.get("textStyle"), dict)
            or run["textStyle"].get("fontSize") != "12px"):
        raise RecipeError("textbox.padding.compact: unsupported textbox run or font")
    vco = model.get("visualContainerObjects")
    if not isinstance(vco, dict) or "padding" in vco:
        raise RecipeError("textbox.padding.compact: padding must be undeclared")
    val = str(op["value"]) + "D"
    return {"page": page, "visual": visual, "path": path, "old": None,
            "new": [{"properties": {side: {"expr": {"Literal": {"Value": val}}}
                                   for side in ("top", "bottom", "left", "right")}}]}


def bind_operation(op: dict, visual_doc: dict | None,
                   canvas: tuple[int, int] = (0, 0)) -> dict:
    """Bind any typed op; RecipeError names the exact violated rule."""
    if not isinstance(op, dict):
        raise RecipeError("operation must be an object")
    op_type = op.get("type", "")
    if op_type in LEAF_OPS:
        if not isinstance(visual_doc, dict):
            raise RecipeError(f"{op_type}: visual document required")
        return {"op": op_type, **bind_leaf(op, visual_doc)}
    if op_type in FORMAT_OPS:
        if not isinstance(visual_doc, dict):
            raise RecipeError(f"{op_type}: visual document required")
        if op_type == "format.unset_override":
            return {"op": op_type, **bind_format_unset(op, visual_doc)}
        if op_type == "format.declare_explicit":
            return {"op": op_type, **bind_format_declare(op, visual_doc)}
        return {"op": op_type, **bind_format_set(op, visual_doc)}
    if op_type in GEOMETRY_OPS:
        if not isinstance(visual_doc, dict):
            raise RecipeError(f"{op_type}: visual document required")
        return {"op": op_type, **bind_geometry(op, visual_doc, canvas)}
    if op_type == "card.category_label.hide":
        if not isinstance(visual_doc, dict):
            raise RecipeError("card.category_label.hide: visual document required")
        return {"op": op_type, **bind_card_category_label_hide(op, visual_doc)}
    if op_type == "textbox.padding.compact":
        if not isinstance(visual_doc, dict):
            raise RecipeError("textbox.padding.compact: visual document required")
        return {"op": op_type, **bind_textbox_padding_compact(op, visual_doc)}
    if op_type == "sort.set":
        if not isinstance(visual_doc, dict):
            raise RecipeError("sort.set: visual document required")
        return {"op": op_type, **bind_sort(op, visual_doc)}
    if op_type == "chart.replace":
        return {"op": op_type, **bind_replace(op)}
    raise RecipeError(f"unknown operation type: {op_type!r}")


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
