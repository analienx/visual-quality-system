"""Page-insight inventory emitter: what each page delivers, per visual.

Walks a ``*.Report`` folder through the unified PBIR reader and records,
for every page and visual, the bound measures, dimensions, and query roles
straight from PBIR ``queryState`` projections — the machine-readable "what
insight lives where" record. An optional ``*.SemanticModel`` definition dir
adds TMDL ``dataCategory`` values so map rules can prove (or fail to prove)
geographic bindings. Read-only; anything unproven stays ``None`` or is
omitted, never inferred.

Shapes here are grounded in real PBIR: decomposition trees expose
``Analyze``/``ExplainBy`` roles, maps expose ``Category``/``Size``,
titles live under ``visualContainerObjects.title``. Unknown roles and
field kinds are carried through as unclassified facts, not guessed.
Geometry (PBIR ``position`` blocks incl. ``z`` layering) and map label
configuration are measured the same way: finite numbers and literals
only — NaN/Infinity prove no geometry. Filters count at visual, page, and report scope. Bookmark snapshots
(name, targets, active section, filter entities, groups) and per-page
visual interactions are exposed as static facts for repair invariants;
only their live *effects* still need Desktop behavior.
"""
from __future__ import annotations

import json
import math

TREE_TYPE = "decompositiontreevisual"
MAP_TYPES = frozenset({"map", "filledmap", "shapemap", "azuremap", "arcgismap"})

INSIGHT_COMPARISON_CONTRACT = "vqs.insight-comparison/2"

# Only roles with known meaning participate in duplicate comparisons.
# Unknown visual types and bound roles remain explicitly unsupported.
_CARTESIAN_TYPES = frozenset({
    "barchart", "columnchart", "clusteredbarchart", "clusteredcolumnchart",
    "stackedbarchart", "stackedcolumnchart", "hundredpercentstackedbarchart",
    "hundredpercentstackedcolumnchart", "linechart", "areachart",
    "stackedareachart",
})
_CARTESIAN_ROLES = {"category": "category", "y": "value", "series": "series",
                    "tooltips": "tooltip"}
_ROLE_REGISTRY = {
    **{kind: _CARTESIAN_ROLES for kind in _CARTESIAN_TYPES},
    "donutchart": {"category": "category", "y": "value", "tooltips": "tooltip"},
    "piechart": {"category": "category", "y": "value", "tooltips": "tooltip"},
    "card": {"values": "value"},
    "cardvisual": {"data": "value"},
    "multirowcard": {"values": "value"},
    "pivottable": {"rows": "row", "columns": "column", "values": "value"},
    "map": {"category": "category", "size": "value", "tooltips": "tooltip"},
    "filledmap": {"category": "category", "values": "value", "tooltips": "tooltip"},
    "shapemap": {"category": "category", "value": "value", "tooltips": "tooltip"},
    "decompositiontreevisual": {"analyze": "value", "explainby": "explain"},
    "slicer": {"values": "category"},
}
_PERCENT_TYPES = frozenset({
    "hundredpercentstackedbarchart", "hundredpercentstackedcolumnchart",
})


def _finite(value: object) -> float | None:
    """Finite PBIR numbers; bools, strings, NaN, and infinities never qualify."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _title(node: dict) -> str | None:
    """Declared container title text, or None when the visual has none."""
    try:
        containers = node.get("visualContainerObjects", {})
        first = containers.get("title", [])[0]
        raw = first["properties"]["text"]["expr"]["Literal"]["Value"]
    except (KeyError, IndexError, TypeError, AttributeError):
        return None
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if len(text) >= 2 and text.startswith("'") and text.endswith("'"):
        text = text[1:-1]
    return text or None


def _slot_text(slot: object, *keys: str) -> str:
    """Walk nested dicts defensively; non-dict links yield ""."""
    node = slot
    for key in keys:
        if not isinstance(node, dict):
            return ""
        node = node.get(key)
    return node if isinstance(node, str) else ""


def _ref_parts(field: dict) -> tuple[str | None, str | None, str | None]:
    """Split a projection field into (kind, entity, property).

    T04: Aggregation expressions unwrap to their underlying
    Column/Measure (or direct SourceRef), keeping the Aggregation
    identity so aggregates never mis-resolve as bare labels.
    """
    if not isinstance(field, dict):
        return None, None, None
    for kind in ("Measure", "Column"):
        slot = field.get(kind)
        if not isinstance(slot, dict):
            continue
        entity = _slot_text(slot, "Expression", "SourceRef", "Entity")
        prop = _slot_text(slot, "Property")
        if entity and prop:
            return kind, entity, prop
        return kind, None, None
    slot = field.get("Aggregation")
    if isinstance(slot, dict):
        expression = slot.get("Expression")
        if isinstance(expression, dict):
            for sub in ("Column", "Measure"):
                subslot = expression.get(sub)
                if not isinstance(subslot, dict):
                    continue
                entity = _slot_text(subslot, "Expression", "SourceRef",
                                    "Entity")
                prop = _slot_text(subslot, "Property")
                if entity and prop:
                    return "Aggregation", entity, prop
            entity = _slot_text(expression, "SourceRef", "Entity")
            prop = _slot_text(slot, "Property")
            if entity and prop:
                return "Aggregation", entity, prop
        return "Aggregation", None, None
    return None, None, None


def _aggregation_function(field: dict) -> str | int | None:
    """Aggregation function label/code when the field carries one."""
    slot = field.get("Aggregation") if isinstance(field, dict) else None
    if not isinstance(slot, dict):
        return None
    func = slot.get("Function", slot.get("function"))
    return func if isinstance(func, (str, int)) else None


def _query_fields(node: dict) -> dict[str, dict[str, list]]:
    """Map each query role to its measure/dimension/field refs.

    Refs whose field shape is unknown keep their ``queryRef`` label under
    ``fields`` so grain rules can see something is bound without guessing
    its kind. Dotted refs keep the historical ``Entity.Property`` string
    form; structured ``*_structured`` lists preserve entity/property
    separately so dotted table names never mis-split downstream.
    """
    roles: dict[str, dict[str, list]] = {}
    state = node.get("query", {})
    state = state.get("queryState", {}) if isinstance(state, dict) else {}
    if not isinstance(state, dict):
        return roles
    for role, content in state.items():
        slot = roles.setdefault(role, {"measures": [], "dimensions": [],
                                       "fields": [], "measures_structured": [],
                                       "dimensions_structured": []})
        if not isinstance(content, dict):
            continue
        projections = content.get("projections", [])
        if not isinstance(projections, list):
            continue
        for projection in projections:
            if not isinstance(projection, dict):
                continue
            kind, entity, prop = _ref_parts(projection.get("field", {}))
            label = (projection.get("queryRef")
                     or projection.get("query_ref")
                     or projection.get("nativeQueryRef"))
            if kind == "Measure" and entity and prop:
                slot["measures"].append(f"{entity}.{prop}")
                slot["measures_structured"].append({"entity": entity,
                                                   "property": prop})
            elif kind == "Aggregation" and entity and prop:
                slot["measures"].append(f"{entity}.{prop}")
                structured: dict[str, object] = {"entity": entity,
                                                 "property": prop}
                func = _aggregation_function(projection.get("field", {}))
                if func is not None:
                    structured["aggregation"] = func
                slot["measures_structured"].append(structured)
            elif kind == "Column" and entity and prop:
                slot["dimensions"].append(f"{entity}.{prop}")
                slot["dimensions_structured"].append({"entity": entity,
                                                     "property": prop})
            elif isinstance(label, str) and label:
                slot["fields"].append(label)
    return roles


def _comparison_bindings(node: dict) -> dict:
    """Extract a complete, role-aware multiset or record missing coverage."""
    visual_type = node.get("visualType")
    roles = _ROLE_REGISTRY.get(visual_type.casefold()) if isinstance(visual_type, str) else None
    query = node.get("query")
    state = query.get("queryState") if isinstance(query, dict) else None
    if (roles is None or not isinstance(state, dict)
            or set(query) - {"queryState", "sortDefinition"}):
        return {"state": "unsupported", "items": []}
    items = []
    for role, content in state.items():
        semantic = roles.get(role.casefold()) if isinstance(role, str) else None
        if (not isinstance(content, dict) or set(content) != {"projections"}
                or not isinstance(content.get("projections"), list)):
            return {"state": "unsupported", "items": []}
        projections = content["projections"]
        if projections and semantic is None:
            return {"state": "unsupported", "items": []}
        for projection in projections:
            if (not isinstance(projection, dict)
                    or set(projection) - {"field", "queryRef", "nativeQueryRef", "displayName", "active"}
                    or projection.get("active", True) is not True):
                return {"state": "unsupported", "items": []}
            field = projection.get("field")
            if not _comparison_field_supported(field):
                return {"state": "unsupported", "items": []}
            kind, entity, prop = _ref_parts(field)
            if kind not in {"Column", "Measure", "Aggregation"} or not entity or not prop:
                return {"state": "unsupported", "items": []}
            aggregation = None
            if kind == "Aggregation":
                aggregation = _aggregation_function(field)
                if (isinstance(aggregation, bool)
                        or not isinstance(aggregation, (int, str))
                        or aggregation == ""):
                    return {"state": "unsupported", "items": []}
            if kind == "Column" and semantic == "value":
                # A bare value column can acquire an implicit aggregation.
                return {"state": "unsupported", "items": []}
            role_class = ("auxiliary" if semantic == "tooltip" else
                          "dimension" if kind == "Column" else "measure")
            target_kind = (next(iter(field["Aggregation"]["Expression"]))
                           if kind == "Aggregation" else kind)
            items.append({"role": semantic, "class": role_class, "kind": kind,
                          "entity": entity, "property": prop,
                          "aggregation": aggregation, "target_kind": target_kind})
    items.sort(key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False))
    return {"state": "complete", "items": items}


def _comparison_field_supported(field: object) -> bool:
    """Accept only unambiguous field expressions understood by the comparison."""
    if not isinstance(field, dict) or len(field) != 1:
        return False
    kind, slot = next(iter(field.items()))
    if not isinstance(slot, dict):
        return False
    if kind == "Aggregation":
        if set(slot) not in ({"Expression", "Function"}, {"Expression", "function"}):
            return False
        return _comparison_field_supported(slot["Expression"])
    if kind not in {"Column", "Measure"} or set(slot) != {"Expression", "Property"}:
        return False
    expression = slot["Expression"]
    if not isinstance(expression, dict) or set(expression) != {"SourceRef"}:
        return False
    source = expression["SourceRef"]
    return (isinstance(source, dict) and set(source) == {"Entity"}
            and isinstance(source["Entity"], str) and bool(source["Entity"])
            and isinstance(slot["Property"], str) and bool(slot["Property"]))


def _comparison_predicate(entry: dict) -> dict | None:
    """Recognize a single-column literal IN predicate, including negation."""
    if entry.get("type") != "Categorical" or entry.get("howCreated", "User") != "User":
        return None
    query = entry.get("filter")
    if not isinstance(query, dict) or set(query) != {"Version", "From", "Where"}:
        return None
    sources, where = query["From"], query["Where"]
    if (type(query["Version"]) is not int or query["Version"] != 2
            or not isinstance(sources, list) or len(sources) != 1
            or not isinstance(where, list) or len(where) != 1):
        return None
    source, clause = sources[0], where[0]
    if (not isinstance(source, dict) or set(source) != {"Name", "Entity", "Type"}
            or not isinstance(source["Name"], str) or not source["Name"]
            or not isinstance(source["Entity"], str) or not source["Entity"]
            or type(source["Type"]) is not int or source["Type"] != 0
            or not isinstance(clause, dict) or set(clause) != {"Condition"}):
        return None
    condition = clause["Condition"]
    if not isinstance(condition, dict):
        return None
    negated = "Not" in condition
    if negated:
        if set(condition) != {"Not"} or not isinstance(condition["Not"], dict):
            return None
        negation = condition["Not"]
        if set(negation) != {"Expression"} or not isinstance(negation["Expression"], dict):
            return None
        condition = negation["Expression"]
    if set(condition) != {"In"} or not isinstance(condition["In"], dict):
        return None
    membership = condition["In"]
    expressions, values = membership.get("Expressions"), membership.get("Values")
    if (set(membership) != {"Expressions", "Values"} or not isinstance(expressions, list)
            or len(expressions) != 1 or not isinstance(values, list) or not values):
        return None
    column = expressions[0]
    if not isinstance(column, dict) or set(column) != {"Column"}:
        return None
    column = column["Column"]
    if not isinstance(column, dict) or set(column) != {"Expression", "Property"}:
        return None
    reference = column["Expression"]
    if (not isinstance(reference, dict) or set(reference) != {"SourceRef"}
            or not isinstance(reference["SourceRef"], dict)
            or reference["SourceRef"] != {"Source": source["Name"]}
            or not isinstance(column["Property"], str) or not column["Property"]):
        return None
    if _ref_parts(entry.get("field")) != ("Column", source["Entity"], column["Property"]):
        return None
    literals = []
    for row in values:
        if not isinstance(row, list) or len(row) != 1 or not isinstance(row[0], dict):
            return None
        literal = row[0]
        if (set(literal) != {"Literal"} or not isinstance(literal["Literal"], dict)
                or set(literal["Literal"]) != {"Value"}
                or not isinstance(literal["Literal"]["Value"], str)):
            return None
        literals.append(literal["Literal"]["Value"])
    return {"operator": "not_in" if negated else "in", "entity": source["Entity"],
            "property": column["Property"], "values": sorted(set(literals))}


def _comparison_filters(doc: object) -> dict:
    """Extract supported filter predicates without assuming malformed means empty."""
    if not isinstance(doc, dict):
        return {"state": "unsupported", "predicates": []}
    if "filterConfig" not in doc:
        return {"state": "complete", "predicates": []}
    config = doc["filterConfig"]
    if (not isinstance(config, dict) or set(config) - {"filters", "filterSortOrder"}
            or not isinstance(config.get("filters"), list)):
        return {"state": "unsupported", "predicates": []}
    predicates = []
    metadata = {"name", "field", "type", "howCreated", "displayName",
                "isHiddenInViewMode", "isLockedInViewMode"}
    for entry in config["filters"]:
        if not isinstance(entry, dict) or set(entry) - metadata - {"filter"}:
            return {"state": "unsupported", "predicates": []}
        if (not isinstance(entry.get("name"), str) or not entry["name"]
                or not isinstance(entry.get("type"), str) or not entry["type"]):
            return {"state": "unsupported", "predicates": []}
        if "field" in entry:
            kind, entity, prop = _ref_parts(entry["field"])
            if kind not in {"Column", "Measure"} or not entity or not prop:
                return {"state": "unsupported", "predicates": []}
        elif entry["type"] not in {"Include", "Exclude"}:
            return {"state": "unsupported", "predicates": []}
        if "filter" not in entry:
            continue
        predicate = _comparison_predicate(entry)
        if predicate is None:
            return {"state": "unsupported", "predicates": []}
        predicates.append(predicate)
    predicates.sort(key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False))
    return {"state": "complete", "predicates": predicates}


def _has_format_property(group: object, key: str) -> bool:
    entries = group if isinstance(group, list) else [group]
    return any(isinstance(entry, dict) and isinstance(entry.get("properties"), dict)
               and key in entry["properties"] for entry in entries)


def _saved_slicer_filter(visual: dict) -> bool:
    from vqs.theme import SLICER_TYPES

    node = visual.get("visual")
    kind = node.get("visualType") if isinstance(node, dict) else None
    if not isinstance(kind, str) or kind not in SLICER_TYPES:
        return False
    objects = node.get("objects")
    return isinstance(objects, dict) and _has_format_property(objects.get("general"), "filter")


def _interaction_targets(page: dict) -> set[str] | None:
    """Explicit interactions need live evidence for their affected visual."""
    interactions = page.get("visualInteractions", [])
    if not isinstance(interactions, list):
        return None
    targets = set()
    for item in interactions:
        if (not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key]
                for key in ("source", "target", "type"))):
            return None
        targets.add(item["target"])
    return targets


def _comparison_analysis(node: dict, report: object, page: dict, visual: dict,
                         *, page_context_unknown: bool = False) -> dict:
    visual_type = node.get("visualType")
    kind = visual_type.casefold() if isinstance(visual_type, str) else ""
    # These describe the visual transform, not the model measure's unit.
    # Pie/donut presentations may express a part-to-whole relationship whose
    # interpretation cannot be inferred from the visual type alone. An
    # explicit axis scale also needs evidence beyond a source-value mode.
    mode = "percent_of_total" if kind in _PERCENT_TYPES else "source_value"
    objects = node.get("objects", {})
    axis_override = isinstance(objects, dict) and any(
        _has_format_property(group, "axisScale") for group in objects.values())
    presentation = {"state": "complete", "mode": mode} if (
        kind in _ROLE_REGISTRY and kind not in {"piechart", "donutchart"} and not axis_override) else {
        "state": "unsupported", "mode": None}
    page_filters = ({"state": "unsupported", "predicates": []} if page_context_unknown
                    else _comparison_filters(page))
    return {"contract": INSIGHT_COMPARISON_CONTRACT,
            "bindings": _comparison_bindings(node),
            "filters": {"report": _comparison_filters(report),
                        "page": page_filters,
                        "visual": _comparison_filters(visual)},
            "presentation": presentation}


# PBIR filter entries carrying only these keys prove no restriction, so
# they cannot differentiate two visuals' numbers. Any extra key (values,
# conditions, operators, ...) means the filter may restrict rows.
_FILTER_STRUCTURAL_KEYS = frozenset({"name", "field", "type"})


def _valued_filters_in(doc: dict) -> int:
    """Count valued filters in one filterConfig-bearing document."""
    config = doc.get("filterConfig", {})
    filters = config.get("filters", []) if isinstance(config, dict) else []
    if not isinstance(filters, list):
        return 0
    count = 0
    for entry in filters:
        if not isinstance(entry, dict):
            continue
        if set(entry) - _FILTER_STRUCTURAL_KEYS:
            count += 1
    return count


def _bookmark_filter_entities(doc: dict) -> tuple[list[str], bool]:
    """Entity names a bookmark snapshot filters; (entities, malformed).

    Each filter group list is guarded independently: one malformed key
    never crashes the inventory and never hides the well-formed half.
    """
    state = doc.get("explorationState", {})
    filters = state.get("filters", {}) if isinstance(state, dict) else {}
    if not isinstance(filters, dict):
        return [], True
    entities: set[str] = set()
    malformed = False
    for key in ("byExpr", "byColumn"):
        part = filters.get(key, [])
        if not isinstance(part, list):
            malformed = True
            continue
        for group in part:
            if not isinstance(group, dict):
                continue
            expr = group.get("expression", {})
            if not isinstance(expr, dict):
                continue
            for kind in ("Column", "Measure"):
                slot = expr.get(kind, {})
                name = _slot_text(slot, "Expression", "SourceRef", "Entity")
                if name:
                    entities.add(name)
    return sorted(entities), malformed


def _bookmark_facts(found: dict) -> tuple[list[dict], list[dict]]:
    """Shape bookmark snapshots + groups for repair invariants.

    Identity falls back to the file key when ``name`` is missing (the
    reader records the gap); nothing is inferred beyond the snapshot.
    Malformed filter shapes yield an issue plus the proven entities,
    never a crash.
    """
    groups: dict[str, str] = {}
    for group in found.get("bookmark_groups", []) or []:
        if not isinstance(group, dict):
            continue
        gid = group.get("name", "")
        gname = group.get("displayName", gid)
        label = gname if isinstance(gname, str) else gid
        children = group.get("children", [])
        for child in children if isinstance(children, list) else []:
            name = child.get("name") if isinstance(child, dict) else child
            if isinstance(name, str) and name:
                groups[name] = label
    facts = []
    issues = []
    for key in sorted(found.get("bookmarks", {}) or {}):
        doc = found["bookmarks"][key]
        name = doc.get("name") if isinstance(doc.get("name"), str) else key
        display = doc.get("displayName")
        options = doc.get("options", {})
        targets = options.get("targetVisualNames", []) if isinstance(
            options, dict) else []
        state = doc.get("explorationState", {})
        section = state.get("activeSection") if isinstance(state, dict) else None
        entities, malformed = _bookmark_filter_entities(doc)
        if malformed:
            issues.append({"rule": "bookmark_filters_unsupported",
                           "bookmark": name})
        facts.append({
            "id": name,
            "display_name": display if isinstance(display, str) else None,
            "target_visuals": targets if isinstance(targets, list) else [],
            "active_section": section if isinstance(section, str) else None,
            "filter_entities": entities,
            "group": groups.get(name)})
    return facts, issues


def _column_categories(model_dir: str) -> dict[tuple[str, str], str]:
    """Map (table, column) to TMDL dataCategory, exact and folded keys."""
    from vqs.data.tmdl import inventory_model

    categories: dict[tuple[str, str], str] = {}
    inventory = inventory_model(model_dir)
    for table, content in inventory.get("tables", {}).items():
        props = content.get("column_props", {})
        for column, values in props.items():
            found = values.get("dataCategory")
            if isinstance(found, str) and found.strip():
                value = found.strip().strip("'\"")
                categories[(table, column)] = value
                categories[(table.casefold(), column.casefold())] = value
    return categories


def _geometry(visual: dict) -> dict | None:
    """Position rect incl. z layer, or None when the visual proves none."""
    pos = visual.get("position", {})
    if not isinstance(pos, dict):
        return None
    rect = {key: _finite(pos.get(key)) for key in ("x", "y", "width", "height")}
    if any(v is None for v in rect.values()):
        return None
    if rect["width"] < 0 or rect["height"] < 0:
        return None
    z_value = _finite(pos.get("z"))
    rect["z"] = z_value if z_value is not None else 0.0
    return rect


def _page_size(page: dict) -> dict | None:
    width, height = _finite(page.get("width")), _finite(page.get("height"))
    if width is None or height is None or width <= 0 or height <= 0:
        return None
    return {"width": width, "height": height}


def _label_facts(node: dict) -> dict:
    """Only explicit PBIR label/heatmap visibility is proven.

    An absent categoryLabels property can be inherited. Presence of a
    heatMap formatting object likewise does not prove that it is enabled.
    """
    objects = node.get("objects", {})
    if not isinstance(objects, dict):
        return {"labels_shown": None, "heatmap": None}

    def explicit_show(key: str) -> bool | None:
        group = objects.get(key)
        try:
            raw = group[0]["properties"]["show"]["expr"]["Literal"]["Value"]
        except (KeyError, IndexError, TypeError, AttributeError):
            return None
        if raw is True or raw == "true":
            return True
        if raw is False or raw == "false":
            return False
        return None

    return {
        "labels_shown": explicit_show("categoryLabels"),
        "heatmap": explicit_show("heatMap") if "heatMap" in objects else False,
    }


def page_insights(report_dir: str, model_dir: str | None = None) -> dict:
    """Inventory what insight each page delivers, plus rule-ready params.

    Returns ``pages`` (full per-visual inventory with titles, roles,
    measures, dimensions, and a ``customized`` flag for visuals that
    declare any format objects), ``visuals`` (flat grain list for the
    duplication rules), ``trees`` (decomposition-tree bindings),
    ``maps`` (map-family location bindings with model categories and
    label facts), ``layout`` (flat geometry list with z layers for the
    overlap rule), ``page_bounds`` (per-page sizes with member geometry),
    ``bookmarks`` (snapshot id, targets, active section, filter entities,
    group), per-page ``interactions`` (raw visualInteractions), and
    ``coverage`` (parse issues plus parsed counts; malformed files
    are skipped with issues, never silently and never crashing).
    ``filter_scopes`` carries visual/page/report valued-filter counts;
    ``valued_filters`` stays visual+page because a report-level filter
    restricts every visual equally and cannot differentiate a pair.
    Raises OSError when the report folder is unreadable.
    """
    import os

    from vqs.data.tmdl import split_table_field
    from vqs.pbir import (
        is_visual_group,
        read_report_files,
        resolve_visual_canvas_geometry,
    )

    if not os.path.isdir(report_dir):
        raise OSError(f"report folder not found: {report_dir}")
    found = read_report_files(report_dir)
    if any(issue["rule"] == "report_unreadable" for issue in found["issues"]):
        raise OSError(f"report folder not found: {report_dir}")
    report_doc = found.get("report")
    report_filters = (_valued_filters_in(report_doc)
                      if isinstance(report_doc, dict) else 0)
    extra_issues: list[dict] = []
    categories = _column_categories(model_dir) if model_dir else {}
    known_tables = {table for table, _ in categories}
    pages = []
    visuals = []
    trees = []
    maps = []
    layout = []
    page_bounds = []
    for page_id in found["order"]:
        page = found["pages"].get(page_id)
        if page is None:
            continue
        display = page.get("displayName")
        page_filters = _valued_filters_in(page)
        saved_filter = any(_saved_slicer_filter(visual) for (pid, _), visual in found["visuals"].items()
                           if pid == page_id)
        interaction_targets = _interaction_targets(page)
        entries = []
        page_visuals = {
            vid: found["visuals"][(pid, vid)]
            for (pid, vid) in sorted(found["visuals"])
            if pid == page_id
        }
        for (pid, visual_id) in sorted(found["visuals"]):
            if pid != page_id:
                continue
            visual = found["visuals"][(pid, visual_id)]
            if is_visual_group(visual):
                group = visual["visualGroup"]
                group_entry: dict = {
                    "visual": visual_id,
                    "type": "visualGroup",
                    "container_kind": "visualGroup",
                    "group_mode": group["groupMode"],
                    "title": group.get("displayName", ""),
                    "measures": [],
                    "dimensions": [],
                    "roles": {},
                    "customized": False,
                }
                if visual.get("isHidden") is True:
                    group_entry["is_hidden"] = True
                entries.append(group_entry)
                continue
            node = visual.get("visual", {})
            if not isinstance(node, dict):
                continue
            visual_type = node.get("visualType", "?")
            roles = _query_fields(node)
            measures = sorted({ref for role in roles.values()
                               for ref in role["measures"]})
            dimensions = sorted({ref for role in roles.values()
                                 for ref in role["dimensions"]})
            objects = node.get("objects", {})
            entry = {"visual": visual_id, "type": visual_type,
                     "title": _title(node), "measures": measures,
                     "dimensions": dimensions, "roles": roles,
                     "customized": isinstance(objects, dict)
                     and len(objects) > 0}
            # Native PBIR explicitly hides these visuals (or hides an ancestor
            # visualGroup). Retain them in the source inventory for coverage,
            # bookmarks, audit and model identity, but never treat their
            # geometry or displayed insight as an on-canvas issue needing an
            # autofix. Only boolean True proves hidden.
            geom = (resolve_visual_canvas_geometry(page_visuals, visual_id)
                    if visual.get("parentGroupName") is not None else None)
            if visual.get("isHidden") is True or (
                    geom is not None and geom.get("effective_hidden") is True):
                entry["is_hidden"] = True
                entries.append(entry)
                continue
            entries.append(entry)
            if geom is not None:
                if geom["error"] is None and isinstance(geom["canvas_position"], dict):
                    cp = geom["canvas_position"]
                    rect = {
                        "x": float(cp["x"]), "y": float(cp["y"]),
                        "width": float(cp["width"]), "height": float(cp["height"]),
                        "z": float(cp.get("z", 0.0)),
                    }
                else:
                    rect = None
            else:
                rect = _geometry(visual)
            if rect is not None:
                layout.append({"page": page_id, "visual": visual_id,
                               "bound": bool(measures or dimensions), **rect})
            else:
                # F09: unproven geometry is a coverage issue with its
                # source IDs, never a silent layout skip.
                extra_issues.append({"rule": "visual_geometry_unproven",
                                     "page": page_id, "visual": visual_id})
            visual_filters = _valued_filters_in(visual)
            if measures or dimensions or "query" in node:
                visuals.append({"page": page_id, "visual": visual_id,
                                "type": visual_type, "measures": measures,
                                "dimensions": dimensions,
                                "valued_filters": visual_filters + page_filters,
                                "filter_scopes": {"visual": visual_filters,
                                                  "page": page_filters,
                                                  "report": report_filters},
                                "analysis": _comparison_analysis(
                                    node, report_doc, page, visual,
                                    page_context_unknown=(saved_filter or interaction_targets is None
                                                          or visual_id in interaction_targets))})
            # Tree/map classification is independent of parseable refs: a
            # tree or map with no bindings is a broken visual the rules
            # must see (missing_analyze / no_location_field), not a skip.
            folded = str(visual_type).casefold()
            if folded == TREE_TYPE:
                lowered = {role.casefold(): refs
                           for role, refs in roles.items()}
                trees.append({"page": page_id, "visual": visual_id,
                              "analyze": sorted(
                                  lowered.get("analyze", {}).get(
                                      "measures", [])),
                              "explain_by": sorted(
                                  lowered.get("explainby", {}).get(
                                      "dimensions", [])),
                              "unrecognized_roles": bool(
                                  roles) and "analyze" not in lowered
                              and "explainby" not in lowered})
            elif folded in MAP_TYPES:
                locations = dimensions
                resolved = {}
                for ref in locations:
                    table, _, column = ref.partition(".")
                    hit = categories.get((table, column))
                    if hit is None:
                        table_guess, column_guess = split_table_field(
                            ref, {t: True for t in known_tables})
                        if table_guess and column_guess:
                            hit = categories.get((table_guess, column_guess))
                    if hit is None:
                        hit = categories.get(
                            (table.casefold(), column.casefold()))
                    resolved[ref] = hit
                maps.append({"page": page_id, "visual": visual_id,
                             "type": visual_type, "locations": locations,
                             "categories": resolved,
                             **_label_facts(node)})
        raw_interactions = page.get("visualInteractions", [])
        if raw_interactions is None:
            raw_interactions = []
        if not isinstance(raw_interactions, list):
            extra_issues.append({"rule": "interactions_unsupported",
                                 "page": page_id})
            raw_interactions = []
        pages.append({"page": page_id,
                      "display_name": display if isinstance(display, str)
                      else None,
                      "visuals": entries,
                      "interactions": raw_interactions})
        size = _page_size(page)
        members = [{"visual": v["visual"], "x": v["x"], "y": v["y"],
                    "width": v["width"], "height": v["height"]}
                   for v in layout if v["page"] == page_id]
        if members:
            # Pages without a measurable size stay in the list with null
            # bounds so the rule reports unknown instead of passing blind.
            size = size if size is not None else {"width": None,
                                                 "height": None}
            page_bounds.append({"page": page_id, **size,
                                "visuals": members})
    bookmark_facts, bookmark_issues = _bookmark_facts(found)
    coverage = {"issues": [*found["issues"], *extra_issues,
                              *bookmark_issues],
                "parsed_pages": len(pages),
                "parsed_visuals": sum(len(p["visuals"]) for p in pages)}
    return {"pages": pages, "visuals": visuals, "trees": trees,
            "maps": maps, "layout": layout, "page_bounds": page_bounds,
            "bookmarks": bookmark_facts, "coverage": coverage}
