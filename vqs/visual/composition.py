"""PBIR-declared composition facts for deterministic layout and spacing review.

Geometry and explicit caption/style declarations can prove a *layout-policy*
violation. They cannot prove how the application actually rendered pixels;
every repaired report still requires a fresh full-canvas screenshot review.
"""
from __future__ import annotations

import math
import re
from typing import Any

_NUM_LITERAL_RE = re.compile(r"^-?\d+(?:\.\d+)?[DLFMdlfm]?$")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def _literal(slot: Any) -> Any:
    if not isinstance(slot, dict):
        return None
    try:
        value = slot["expr"]["Literal"]["Value"]
    except (KeyError, TypeError):
        return None
    if isinstance(value, str) and len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _num_literal(slot: Any) -> float | None:
    raw = _literal(slot)
    if type(raw) in (int, float) and math.isfinite(raw):
        return float(raw)
    if isinstance(raw, str):
        token = raw.strip()
        if _NUM_LITERAL_RE.fullmatch(token):
            cleaned = token.rstrip("DLFMdlfm")
            val = float(cleaned)
            return val if math.isfinite(val) else None
    return None


def _bool_literal(slot: Any) -> bool | None:
    raw = _literal(slot)
    if type(raw) is bool:
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    return None


def _color_literal(slot: Any) -> str | None:
    if not isinstance(slot, dict):
        return None
    solid = slot.get("solid")
    if isinstance(solid, dict):
        raw = _literal(solid.get("color"))
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    raw = _literal(slot)
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def _property(owner: Any, group: str, name: str) -> Any:
    if not isinstance(owner, dict):
        return None
    entries = owner.get(group, [])
    if not isinstance(entries, list) or not entries or not isinstance(entries[0], dict):
        return None
    props = entries[0].get("properties", {})
    return _literal(props.get(name)) if isinstance(props, dict) else None


def _property_slot(owner: Any, group: str, name: str) -> Any:
    if not isinstance(owner, dict):
        return None
    entries = owner.get(group, [])
    if not isinstance(entries, list) or not entries or not isinstance(entries[0], dict):
        return None
    props = entries[0].get("properties", {})
    return props.get(name) if isinstance(props, dict) else None


def _default_properties(owner: Any, group: str) -> dict | None:
    """Find a single unconditional property group; do not resolve selectors."""
    entries = owner.get(group) if isinstance(owner, dict) else None
    if (not isinstance(entries, list) or len(entries) != 1
            or not isinstance(entries[0], dict) or set(entries[0]) != {"properties"}):
        return None
    props = entries[0]["properties"]
    return props if isinstance(props, dict) else None


def _default_literal_slot(owner: Any, group: str, name: str) -> dict | None:
    props = _default_properties(owner, group)
    slot = props.get(name) if props is not None else None
    if not isinstance(slot, dict) or set(slot) != {"expr"}:
        return None
    expr = slot["expr"]
    if not isinstance(expr, dict) or set(expr) != {"Literal"}:
        return None
    literal = expr["Literal"]
    if not isinstance(literal, dict) or set(literal) != {"Value"}:
        return None
    return slot


def _default_numeric_property(owner: Any, group: str, name: str) -> float | None:
    slot = _default_literal_slot(owner, group, name)
    if slot is None:
        return None
    value = slot["expr"]["Literal"]["Value"]
    if isinstance(value, str) and not _NUM_LITERAL_RE.fullmatch(value):
        return None
    measured = _num_literal(slot)
    return measured if measured is not None and measured >= 0 else None


def _title_typography(vco: Any) -> tuple[bool | None, str | None, float | None]:
    """Declared default title style, excluding hidden or conditional titles.

    Missing show is inherited/unknown (not a visibility claim); an explicit
    show expression must prove true before treating its style as comparable.
    """
    props = _default_properties(vco, "title")
    if props is None:
        return None, None, None
    slot = _default_literal_slot(vco, "title", "show")
    raw = slot["expr"]["Literal"]["Value"] if slot is not None else None
    shown = (raw if type(raw) is bool else
             raw.casefold() == "true" if isinstance(raw, str) and raw.casefold() in ("true", "false")
             else None)
    if "show" in props and shown is not True:
        return shown, None, None
    family = _literal(_default_literal_slot(vco, "title", "fontFamily"))
    size = _default_numeric_property(vco, "title", "fontSize")
    return (shown, family if isinstance(family, str) and family.strip() else None,
            size if size is not None and size > 0 else None)


def _extract_padding(vco: Any) -> dict[str, float | None]:
    """Only unconditional, uniquely declared nonnegative numeric padding.

    A scoped or conditional object may not apply to the observed state.
    Quoted text is not a numeric literal. Unknown sides remain unknown.
    """
    return {side: _default_numeric_property(vco, "padding", side)
            for side in ("top", "right", "bottom", "left")}


def _extract_filter_years(filter_config: Any) -> list[str]:
    """Extract 4-digit years ONLY from positive inclusion filters (skip Not/Exclude/non-equality)."""
    years: set[str] = set()

    def walk(node: Any, depth: int) -> None:
        if depth > 14:
            return
        if isinstance(node, dict):
            # Skip inverted/exclusion filter entries and negated AST subtrees.
            if node.get("isInvertedSelectionMode") is True:
                return
            if str(node.get("type", "")).casefold() == "exclude":
                return
            if "Not" in node:
                return
            if "Comparison" in node and isinstance(node["Comparison"], dict):
                comp = node["Comparison"]
                # ComparisonKind 0 == Equal; skip GreaterThan/LessThan/NotEqual ranges.
                if comp.get("ComparisonKind") not in (0, None):
                    return
                walk(comp.get("Right"), depth + 1)
                return
            lit = node.get("Literal")
            if isinstance(lit, dict) and isinstance(lit.get("Value"), str):
                text = lit["Value"].strip().strip("'")
                for match in _YEAR_RE.findall(text):
                    years.add(match)
                return
            for key, child in node.items():
                if key == "Not":
                    continue
                walk(child, depth + 1)
        elif isinstance(node, list):
            for child in node:
                walk(child, depth + 1)

    walk(filter_config, 0)
    return sorted(years)


def _extract_field_refs(visual: dict[str, Any]) -> list[str]:
    refs: set[str] = set()
    query = visual.get("query")
    if not isinstance(query, dict):
        return []
    qstate = query.get("queryState")
    if not isinstance(qstate, dict):
        return []
    for role_spec in qstate.values():
        if not isinstance(role_spec, dict):
            continue
        projections = role_spec.get("projections")
        if not isinstance(projections, list):
            continue
        for proj in projections:
            if not isinstance(proj, dict):
                continue
            field = proj.get("field")
            if not isinstance(field, dict):
                continue
            for kind in ("Measure", "Column", "HierarchyLevel"):
                spec = field.get(kind)
                if not isinstance(spec, dict):
                    continue
                prop = spec.get("Property")
                expr = spec.get("Expression")
                source_ref = expr.get("SourceRef") if isinstance(expr, dict) else None
                entity = source_ref.get("Entity") if isinstance(source_ref, dict) else None
                if isinstance(entity, str) and entity and isinstance(prop, str) and prop:
                    refs.add(f"{entity}.{prop}")
    return sorted(refs)


def composition_facts(found: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract actual page/caption/card/padding/style geometry using the unified PBIR reader.

    Uses ``resolve_visual_canvas_geometry`` as the single canvas-space geometry
    authority across grouped and nested-group visuals, while preserving
    ``local_position`` for source-local repair translation. Visuals hidden
    directly or via a hidden visualGroup ancestor are excluded from visible
    composition checks.
    """
    from vqs.pbir import is_visual_group, resolve_visual_canvas_geometry

    pages = []
    for page_id, page in sorted(found.get("pages", {}).items()):
        page_visuals = {
            vid: doc
            for (pid, vid), doc in sorted(found.get("visuals", {}).items())
            if pid == page_id and isinstance(doc, dict)
        }
        members = []
        for (pid, visual_id), doc in sorted(found.get("visuals", {}).items()):
            if pid != page_id:
                continue
            geom = (resolve_visual_canvas_geometry(page_visuals, visual_id)
                    if isinstance(doc, dict) else None)
            # Composition is a rendered-canvas quality check; a PBIR visual
            # hidden directly or via a hidden visualGroup ancestor must not
            # steer reflow. Keep it in the full reader/source inventory.
            if (isinstance(doc, dict) and doc.get("isHidden") is True) or (
                    geom is not None and geom.get("effective_hidden") is True):
                continue
            is_group = is_visual_group(doc) if isinstance(doc, dict) else False
            visual = doc.get("visual", {}) if isinstance(doc, dict) else {}
            visual = visual if isinstance(visual, dict) else {}
            vco = visual.get("visualContainerObjects", {})
            objects = visual.get("objects", {})
            parent_group = (
                doc.get("parentGroupName")
                if isinstance(doc, dict) and isinstance(doc.get("parentGroupName"), str)
                else None
            )
            local_position = doc.get("position") if isinstance(doc, dict) else None
            if parent_group is not None and geom is not None:
                canvas_position = (
                    geom["canvas_position"] if geom["error"] is None else None
                )
                group_chain = list(geom["group_chain"])
            else:
                canvas_position = local_position
                group_chain = []
            label_font_family = (
                _property(objects, "labels", "fontFamily")
                or _property(objects, "categoryLabels", "fontFamily")
            )
            label_font_size = (
                _num_literal(_property_slot(objects, "labels", "fontSize"))
                or _num_literal(_property_slot(objects, "categoryLabels", "fontSize"))
            )
            display_units = _num_literal(_property_slot(objects, "labels", "labelDisplayUnits"))
            precision = _num_literal(_property_slot(objects, "labels", "labelPrecision"))
            title_shown, title_family, title_size = _title_typography(vco)
            member: dict[str, Any] = {
                "visual": visual_id,
                "type": "visualGroup" if is_group else visual.get("visualType"),
                "position": canvas_position,
                "local_position": local_position,
                "slicer_title": _property(vco, "title", "text"),
                "slicer_title_shown": _property(vco, "title", "show"),
                "slicer_header": _property(objects, "header", "text"),
                "slicer_header_shown": _property(objects, "header", "show"),
                "slicer_mode": _property(objects, "data", "mode"),
                "parent_group": parent_group,
                "group_chain": group_chain,
                "is_visual_group": is_group,
                "padding": _extract_padding(vco),
                "title_text": _property(vco, "title", "text"),
                "title_shown": title_shown,
                "title_font_family": title_family,
                "title_font_size": title_size,
                "border_shown": _bool_literal(_property_slot(vco, "border", "show")),
                "border_radius": _num_literal(_property_slot(vco, "border", "radius")),
                "drop_shadow_shown": _bool_literal(_property_slot(vco, "dropShadow", "show")),
                "background_shown": _bool_literal(_property_slot(vco, "background", "show")),
                "background_color": _color_literal(_property_slot(vco, "background", "color")),
                "background_transparency": _num_literal(
                    _property_slot(vco, "background", "transparency"),
                ),
                "value_axis_start": _num_literal(_property_slot(objects, "valueAxis", "start")),
                "value_axis_end": _num_literal(_property_slot(objects, "valueAxis", "end")),
                "display_units": display_units,
                "precision": precision,
                "label_font_family": label_font_family,
                "label_font_size": label_font_size,
                "filter_years": _extract_filter_years(
                    doc.get("filterConfig") if isinstance(doc, dict) else None,
                ),
                "field_refs": _extract_field_refs(visual),
            }
            if geom is not None and geom.get("error") is not None:
                member["geometry_error"] = geom["error"]
            members.append(member)
        pages.append({"page": page_id, "width": page.get("width"),
                      "height": page.get("height"), "visuals": members})
    return pages
