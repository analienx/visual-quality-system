"""PBIR/TMDL facts emitter (WP-19): read-only measurement, no renders.

`measure_report` walks a ``*.Report`` folder (plus an optional
``*.SemanticModel`` definition dir) through the unified PBIR reader and
returns a facts document shaped for `vqs check`: contrast readings for
every honestly-paired text color (majority and minority alike), metric
units, TMDL bindings, and format-declaration cohorts. Anything the
sources cannot prove is omitted — never inferred, never defaulted.

Theme resolution follows the report's own pointer
(``definition/report.json`` themeCollection.customTheme); with no
pointer, exactly one theme candidate is unambiguous, while several
candidates leave selection unknown. Unparseable files are skipped with
explicit coverage issues, never silently.

Known adapter gaps (omitted, not guessed): per-page series-color
assignments (a theme declares slot colors but never proves a page uses
a slot, so ``palette.semantic_consistency`` stays absent until explicit
per-visual series colors are measured); per-visual display-unit
overrides (units come from the model's ``formatString`` only);
per-visual surface inheritance beyond page background plus theme
(unresolvable dynamic styles stay unknown).
"""
from __future__ import annotations

import os
import re
from typing import Any


def _walk(node: Any, path: str = "") -> Any:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk(value, f"{path}[{index}]")
    else:
        yield path, node


def _theme_candidates(report_dir: str) -> list[str]:
    from vqs.pbir import read_report_files

    found = read_report_files(report_dir)
    return sorted(path for path in found["files"]
                  if path.startswith("StaticResources/RegisteredResources/")
                  and path.lower().endswith(".json"))


def _read_theme(report_dir: str, rel: str) -> dict | None:
    import json

    try:
        with open(os.path.join(report_dir, rel), encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _active_theme(report_dir: str, report_doc: dict | None
                  ) -> tuple[dict | None, dict]:
    """Resolve the active theme: pointer, single candidate, else unknown."""
    candidates = _theme_candidates(report_dir)
    pointer = ((report_doc or {}).get("themeCollection", {}) or {}).get(
        "customTheme", {}) or {}
    name = pointer.get("name", "")
    if isinstance(name, str) and name:
        rel = f"StaticResources/RegisteredResources/{name}"
        theme = _read_theme(report_dir, rel)
        if theme is not None and isinstance(theme.get("background"), str):
            return theme, {"selection": "pointer", "theme": name}
        return None, {"selection": "pointer_unresolved", "theme": name}
    usable = [(rel, _read_theme(report_dir, rel)) for rel in candidates]
    usable = [(rel, theme) for rel, theme in usable
              if isinstance((theme or {}).get("background"), str)]
    if len(usable) == 1:
        rel, theme = usable[0]
        return theme, {"selection": "single",
                       "theme": rel.rsplit("/", 1)[-1]}
    if not usable:
        return None, {"selection": "none", "theme": None}
    return None, {"selection": "ambiguous", "theme": None,
                  "candidates": len(usable)}


def _canvas_transparency(properties: dict) -> int | None:
    """Canvas transparency percent, 0 when absent, None when unparsed.

    PBIR carries transparency either as a plain number (0-100) or as
    transparency.expr.Literal.Value ("ND" or a plain number).
    """
    if "transparency" not in properties:
        return 0
    raw = properties["transparency"]
    if isinstance(raw, dict):
        try:
            raw = raw["expr"]["Literal"]["Value"]
        except (KeyError, IndexError, TypeError):
            # S06: a present-but-unresolvable transparency expression
            # (dynamic) is unknown, never invented opaque.
            return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    if isinstance(raw, str):
        text = raw.strip().upper()
        text = text.removesuffix("D")
        if text.isdigit():
            return int(text)
    return None


def _resolve_canvas(page: dict, theme: dict | None) -> tuple[str | None, str | None]:
    """Resolve the source canvas background (F14).

    Canvas (objects.background) wins over the theme fallback; the
    wallpaper (objects.outspace) is never a canvas. Returns
    (background, unresolved): exactly one is set, or both are None
    when no background source exists at all. Malformed colors pass
    through raw so the rule reports unknown instead of a silent skip.
    """
    properties: dict = {}
    try:
        entries = page["objects"]["background"]
        if isinstance(entries, list) and entries:
            candidate = entries[0].get("properties", {})
            if isinstance(candidate, dict):
                properties = candidate
    except (KeyError, IndexError, TypeError, AttributeError):
        properties = {}
    if properties.get("image"):
        return None, "canvas-image"
    transparency = _canvas_transparency(properties) if properties else 0
    if transparency is None:
        return None, "canvas-transparency:unparsed"
    if transparency != 0:
        return None, f"canvas-transparency:{transparency}"
    try:
        color = (properties["color"]["solid"]["color"]["expr"]["Literal"]["Value"])
    except (KeyError, IndexError, TypeError):
        color = None
    if isinstance(color, str) and color:
        if re.fullmatch(r"'#[0-9A-Fa-f]{6}'", color):
            return color.strip("'").upper(), None
        # S06: a painted but non-literal canvas covers the theme, so
        # it cannot resolve or fall through to the theme background.
        return None, "canvas-dynamic-color"
    if properties.get("color") is not None:
        return None, "canvas-dynamic-color"
    if theme is not None:
        fallback = theme.get("background", "")
        if isinstance(fallback, str) and re.fullmatch(
                r"#[0-9A-Fa-f]{6}", fallback):
            return fallback.upper(), None
        if fallback:
            return None, "canvas-theme:unparsed"
    return None, None


def _resolve_visual_background(visual: dict) -> tuple[str | None, str | None]:
    """Resolve one visual's own painted container background (R07).

    Reads ``visualContainerObjects.background[0]`` (official
    visualConfiguration shape): an opaque static literal color
    resolves; ``show: false`` and wholly unconfigured visuals fall
    through to the page canvas; image fills, nonzero or unparsed
    transparency, and non-literal (theme/dynamic) colors yield
    unresolved markers, never a guessed color. Returns
    ``(background, unresolved)`` with at most one set.
    """
    try:
        entries = visual.get("visualContainerObjects", {}).get("background")
        properties = (entries[0].get("properties", {})
                      if isinstance(entries, list) and entries else {})
        if not isinstance(properties, dict):
            properties = {}
    except (AttributeError, IndexError, TypeError):
        properties = {}
    if not properties:
        return None, None
    raw_show = properties.get("show", True)
    show = raw_show
    if isinstance(raw_show, dict):
        expr = raw_show.get("expr", {})
        value = (expr.get("Literal", {}).get("Value")
                 if isinstance(expr, dict) else None)
        show = _literal(value)
    elif isinstance(raw_show, str):
        show = _literal(raw_show)
    if show is False:
        return None, None
    if "show" in properties and show is not True:
        return None, "visual-dynamic-color"
    if properties.get("image"):
        return None, "visual-image"
    transparency = _canvas_transparency(properties)
    if transparency is None:
        return None, "visual-transparency:unparsed"
    if transparency != 0:
        return None, f"visual-transparency:{transparency}"
    color_node = properties.get("color")
    if color_node is None:
        return None, None
    try:
        color = color_node["solid"]["color"]["expr"]["Literal"]["Value"]
    except (KeyError, IndexError, TypeError):
        color = None
    if isinstance(color, str) and re.fullmatch(r"'#[0-9A-Fa-f]{6}'", color):
        return color.strip("'").upper(), None
    return None, "visual-dynamic-color"


def _visual_text_runs(found: dict) -> list[dict]:
    """Explicit text colors with visual/run location preserved.

    One entry per (page, visual, paragraph-index, color) with its run
    count; only literal string colors (explicit evidence) are
    emitted, never inherited or default colors.
    """
    counts: dict[tuple[str, str, int, str], int] = {}
    order: list[tuple[str, str, int, str]] = []

    def visit(node: Any, key: tuple[str, str]) -> None:
        if isinstance(node, dict):
            paragraphs = node.get("paragraphs")
            if isinstance(paragraphs, list):
                for index, para in enumerate(paragraphs):
                    text_runs = (para.get("textRuns")
                                 if isinstance(para, dict) else None)
                    for run in text_runs if isinstance(text_runs, list) else []:
                        if not isinstance(run, dict):
                            continue
                        style = run.get("textStyle") or {}
                        color = (style.get("color")
                                 if isinstance(style, dict) else None)
                        if isinstance(color, str):
                            entry = (key[0], key[1], index,
                                     color.upper())
                            if entry not in counts:
                                order.append(entry)
                            counts[entry] = counts.get(entry, 0) + 1
            for value in node.values():
                visit(value, key)
        elif isinstance(node, list):
            for value in node:
                visit(value, key)

    for page_id in found["order"]:
        for (pid, visual_id), visual in sorted(found["visuals"].items()):
            if pid != page_id:
                continue
            if visual.get("isHidden") is True:
                # Contrast is a rendered-page check. Keep hidden text in
                # the full PBIR inventory, not the visible contrast ratios.
                continue
            node = visual.get("visual", {})
            visit(node.get("objects", {}) if isinstance(node, dict) else {},
                  (page_id, visual_id))
    return [{"page": page, "visual": visual, "paragraph": paragraph,
             "foreground": foreground,
             "count": counts[(page, visual, paragraph, foreground)]}
            for page, visual, paragraph, foreground in order]


def _luminance(hex_color: str) -> float:
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
              for v in rgb]
    return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))


def _ratio(foreground: str, background: str) -> float:
    first, second = sorted((_luminance(foreground), _luminance(background)),
                           reverse=True)
    return (first + 0.05) / (second + 0.05)


def _is_hex(color: str) -> bool:
    return re.fullmatch(r"#[0-9A-F]{6}", color) is not None


def _contrast(found: dict, theme: dict | None) -> dict | None:
    """Every honestly-paired (foreground, background) reading.

    Majority and minority colors alike: a minority white run on white
    must surface, not hide behind the majority color. Each run pairs
    with its own visual's opaque painted background first, else the
    page canvas (theme canvas last); transparent/dynamic visual
    backgrounds and unresolvable canvases emit unresolved readings
    for unknown evidence, never silent canvas pairing. A run with no
    backdrop source at all (no painted layer, no page canvas, no
    theme) is retained as unknown so mandatory contrast blocks
    instead of passing on the remaining runs.
    """
    runs = _visual_text_runs(found)
    if not runs:
        return None
    canvases = {}
    for page_id in found["order"]:
        page = found["pages"].get(page_id)
        if page is not None:
            canvases[page_id] = _resolve_canvas(page, theme)
    readings = []
    for run in runs:
        visual = {}
        for (pid, visual_id), entry in found.get("visuals", {}).items():
            if pid == run["page"] and visual_id == run["visual"]:
                visual = entry.get("visual", {}) if isinstance(entry, dict) else {}
                break
        background, unresolved = _resolve_visual_background(
            visual if isinstance(visual, dict) else {})
        if background is None and unresolved is None:
            background, unresolved = canvases.get(run["page"], (None, None))
        role = ("title" if run["paragraph"] == 0 else "subtitle"
                if run["paragraph"] == 1 else "body")
        reading = {"foreground": run["foreground"], "page": run["page"],
                   "visual": run["visual"], "paragraph": run["paragraph"],
                   "role": role, "count": run["count"]}
        if unresolved is not None:
            reading["unresolved"] = unresolved
        elif background is not None:
            reading["background"] = background
        else:
            # S07: no backdrop source anywhere is retained as unknown
            # so mandatory contrast blocks instead of passing on the
            # remaining runs; pairing a default would fabricate.
            reading["unresolved"] = "backdrop-unknown"
        readings.append(reading)
    if not readings:
        return None
    return {"readings": sorted(readings, key=lambda r: (r["page"], r["role"],
                                                       r["foreground"]))}


def _measure_formats(model_dir: str) -> dict[tuple[str, str], str]:
    from vqs.data.tmdl import inventory_model

    formats: dict[tuple[str, str], str] = {}
    for table, content in inventory_model(model_dir).get("tables", {}).items():
        for measure, props in content.get("measure_props", {}).items():
            value = props.get("formatString", "")
            value = value.strip() if isinstance(value, str) else ""
            formats[(table, measure)] = value
            formats[(table.casefold(), measure.casefold())] = value
    return formats


def _format_of(formats: dict[tuple[str, str], str], dotted: str) -> str:
    """Look up a PBIR Entity.Property ref, tolerating case drift.

    Dotted table names resolve via longest-table match, never naive
    first-dot splitting.
    """
    from vqs.data.tmdl import split_table_field

    if not isinstance(dotted, str) or "." not in dotted:
        return ""
    tables = {table: True for table, _ in formats}
    table, field = split_table_field(dotted, tables)
    if not table or not field:
        return ""
    hit = formats.get((table, field))
    if hit is None:
        hit = formats.get((table.casefold(), field.casefold()), "")
    return hit


def _unit_of(format_string: str) -> str:
    """Classify only what the format string proves.

    A ``%`` scales the value (percent); anything else is carried
    through verbatim so regrouping stays exact without inventing
    currency codes, counts, or point semantics.
    """
    if not format_string:
        return "undeclared"
    if "%" in format_string:
        return "percent"
    return "raw:" + format_string


def _literal(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    if len(text) >= 2 and text.startswith("'") and text.endswith("'"):
        text = text[1:-1]
    match = re.fullmatch(r"(-?\d+(?:\.\d+)?)D", text)
    if match:
        number = float(match.group(1))
        return int(number) if number.is_integer() else number
    if re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        number = float(text)
        return int(number) if number.is_integer() else number
    if text == "true":
        return True
    if text == "false":
        return False
    return text


def _path_steps(path: str) -> list:
    """``/labels[0]/properties/fontSize`` -> ``["labels", 0, "properties", ...]``."""
    steps: list = []
    for segment in path.split("/"):
        if not segment:
            continue
        name, _, rest = segment.partition("[")
        if name:
            steps.append(name)
        for index in re.findall(r"(\d+)\]", "[" + rest if rest else ""):
            steps.append(int(index))
    return steps


def _declarable_path(node: dict, cohort: str) -> list | None:
    """Properties entry where an owner decision may *add* the cohort size.

    Only the first unscoped (selector-free) entry of an already declared
    owner object qualifies, and only while the size is still absent.
    """
    _type, _, rest = cohort.partition("/")
    owner, _, prop = rest.rpartition(".")
    layer = "objects"
    if owner.startswith("vco."):
        layer, owner = "visualContainerObjects", owner[4:]
    container = node.get(layer)
    entries = container.get(owner) if isinstance(container, dict) else None
    if not isinstance(entries, list):
        return None
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or "selector" in entry:
            continue
        properties = entry.get("properties")
        if isinstance(properties, dict) and prop not in properties:
            return ["visual", layer, owner, index, "properties", prop]
        return None
    return None


def _bindings_and_cohorts(found: dict) -> tuple[list[dict], list[dict], list[dict]]:
    from .insights import _aggregation_function, _ref_parts

    # R6-DEC-01: one entry per projection with scoped identity
    # (page/visual/role/projection). queryRef is projection identity
    # *within* a visual, never a report-wide field key: identical
    # labels across visuals/pages/roles must not collapse, and a
    # missing label must block coverage instead of vanishing.
    bindings: list[dict] = []
    units: list[dict] = []
    cohorts: dict[str, dict[str, Any]] = {}
    declarations: dict[tuple[str, str], list[dict]] = {}
    incomplete: set[tuple[str, str]] = set()
    for page_id in found["order"]:
        for (pid, visual_id), visual in sorted(found["visuals"].items()):
            if pid != page_id:
                continue
            node = visual.get("visual", {})
            if not isinstance(node, dict):
                continue
            visual_type = node.get("visualType", "?")
            state = node.get("query", {}).get("queryState", {})
            for role, content in state.items() if isinstance(state, dict) else []:
                # Non-object role content / non-array projections are
                # reported by read_report_files as incomplete metadata.
                projections = (content.get("projections", [])
                               if isinstance(content, dict) else [])
                if not isinstance(projections, list):
                    projections = []
                for index, projection in enumerate(projections):
                    if not isinstance(projection, dict):
                        # R6-E01 (internal review): unknown shapes keep
                        # a scoped diagnostic instead of vanishing.
                        bindings.append({
                            "query_ref": "", "page": page_id,
                            "visual": visual_id, "role": role,
                            "projection": index,
                            "query_ref_missing": True,
                            "actual_unknown": True})
                        continue
                    # T04: the binding carries the structured actual
                    # field (SourceRef entity + property); queryRef is
                    # projection identity only and never resolves.
                    kind, entity, prop = _ref_parts(
                        projection.get("field", {}))
                    if kind == "Measure" and entity and prop:
                        units.append({"measure": f"{entity}.{prop}",
                                      "page": page_id})
                    raw_ref = (projection.get("query_ref")
                               or projection.get("queryRef"))
                    ref = raw_ref if isinstance(raw_ref, str) and raw_ref else ""
                    entry: dict[str, Any] = {
                        "query_ref": ref, "page": page_id,
                        "visual": visual_id, "role": role,
                        "projection": index}
                    if not ref:
                        entry["query_ref_missing"] = True
                        entry["actual_unknown"] = True
                    elif entity and prop and kind in (
                            "Measure", "Column", "Aggregation"):
                        entry["kind"] = kind
                        entry["entity"] = entity
                        entry["property"] = prop
                        if kind == "Aggregation":
                            func = _aggregation_function(
                                projection.get("field", {}))
                            if func is not None:
                                entry["function"] = func
                    else:
                        entry["actual_unknown"] = True
                    bindings.append(entry)
            # Hidden visuals remain available to source/model binding audit,
            # but must not vote in visible typography-consistency cohorts.
            if visual.get("isHidden") is True:
                continue
            # A visual title normally lives in visualContainerObjects, *not*
            # visual.objects. Omitting this layer made mixed explicit/default
            # title sizes invisible (and allowed oversized Desktop defaults
            # beside 12/14-point peer titles). Keep the layers namespaced:
            # objects.title and VCO title are not the same owner.
            for objects, prefix in (
                    (node.get("objects", {}), ""),
                    (node.get("visualContainerObjects", {}), "vco.")):
                for path, value in _walk(objects):
                    segments = [s.split("[")[0] for s in path.split("/") if s]
                    if "Value" not in segments:
                        continue
                    size = [s for s in segments
                            if re.fullmatch(r"(fontSize|textSize)", s)]
                    if not size:
                        continue
                    owner = segments[0]
                    cohort = f"{visual_type}/{prefix}{owner}.{size[0]}"
                    slot = cohorts.setdefault(cohort, {})
                    key = f'{page_id}/{visual_id}'
                    slot[key] = _literal(value)
                    # Exact source address of every explicit declaration,
                    # so an owner decision compiles to precondition-bound
                    # ops instead of guessed paths.
                    layer = ("visualContainerObjects" if prefix
                             else "objects")
                    steps = _path_steps(path)
                    entries = declarations.setdefault((cohort, key), [])
                    if (isinstance(value, str) and len(steps) == 7
                            and isinstance(steps[1], int)
                            and steps[2] == "properties"
                            and steps[4:] == ["expr", "Literal", "Value"]):
                        entries.append({"path": ["visual", layer, *steps[:4]],
                                        "raw": value})
                    else:
                        incomplete.add((cohort, key))
    readings: list[dict] = []
    for cohort in sorted(cohorts):
        for key in sorted(cohorts[cohort]):
            page_id, visual_id = key.split("/", 1)
            reading = {"cohort": cohort, "visual": visual_id,
                       "page": page_id, "value": cohorts[cohort][key]}
            if (cohort, key) not in incomplete:
                reading["declarations"] = declarations.get((cohort, key), [])
            readings.append(reading)
    return bindings, units, readings


def _cohort_nulls(found: dict, readings: list[dict]) -> list[dict]:
    """Add explicit nulls where a declared owner leaves a property default.

    A null means "this visual declares the owner object (e.g. ``header``)
    but not the property", which the sources prove. Visuals without the
    owner object are not members — inventing nulls for them would fail
    cohorts over properties that never applied.
    """
    names = sorted({reading["cohort"] for reading in readings})
    nulls = []
    owners: dict[tuple[str, str, str], set[str]] = {}
    nodes: dict[tuple[str, str], dict] = {}
    for page_id in found["order"]:
        for (pid, visual_id), visual in sorted(found["visuals"].items()):
            if pid != page_id:
                continue
            node = visual.get("visual", {})
            if not isinstance(node, dict):
                continue
            if visual.get("isHidden") is True:
                continue
            visual_type = node.get("visualType", "?")
            objects = node.get("objects", {})
            declared = set(objects) if isinstance(objects, dict) else set()
            vcos = node.get("visualContainerObjects", {})
            if isinstance(vcos, dict):
                declared.update(f"vco.{name}" for name in vcos)
            owners[(visual_type, page_id, visual_id)] = declared
            nodes[(page_id, visual_id)] = node
    seen = {(r["cohort"], r["page"], r["visual"]) for r in readings}
    # Cohort ids embed "{visual_type}/{owner}.{prop}"; real PBIR
    # visualType values never contain "/", so partition is exact.
    for cohort in names:
        visual_type, _, rest = cohort.partition("/")
        owner, _, _prop = rest.rpartition(".")
        for (member_type, page_id, visual_id), declared in owners.items():
            if member_type != visual_type or owner not in declared:
                continue
            if (cohort, page_id, visual_id) not in seen:
                entry = {"cohort": cohort, "visual": visual_id,
                         "page": page_id, "value": None}
                target = _declarable_path(nodes[(page_id, visual_id)], cohort)
                if target is not None:
                    entry["declare_path"] = target
                nulls.append(entry)
    return sorted(readings + nulls,
                  key=lambda item: (item["cohort"], item["page"], item["visual"]))


def measure_report(report_dir: str, model_dir: str | None = None) -> dict:
    """Measure check-ready facts for a PBIR report (plus optional model).

    Returns a facts document for `vqs check`. Rules the sources cannot
    prove are omitted. ``coverage`` records parse issues, theme
    resolution, and parsed counts so nothing is silently skipped.
    Raises OSError when the report folder is unreadable.
    """
    from vqs.pbir import read_report_files

    if not os.path.isdir(report_dir):
        raise OSError(f"report folder not found: {report_dir}")
    found = read_report_files(report_dir)
    theme, theme_info = _active_theme(report_dir, found["report"])
    rules: dict[str, dict] = {}
    # Contrast is a theme rule: without a resolved background the color
    # roles cannot be proven, so it stays omitted. Palette assignments
    # stay omitted unconditionally — see the module docstring.
    contrast = _contrast(found, theme)
    if contrast is not None:
        rules["typography.text_contrast"] = contrast
    bindings, unit_refs, cohort_readings = _bindings_and_cohorts(found)
    cohorts = _cohort_nulls(found, cohort_readings)
    if cohorts:
        rules["typography.format_declaration_consistency"] = {"readings": cohorts}
    facts: dict[str, Any] = {"rules": rules}
    from vqs.pbir import resolve_model_dir, source_inventory

    # F09/D1: the report dataset reference resolves the model when the
    # caller supplies none; dangling references surface below as issues.
    resolved_model = model_dir or resolve_model_dir(report_dir)
    from .insights import page_insights
    inventory = page_insights(report_dir, resolved_model)
    facts["insights"] = {"pages": inventory["pages"]}
    source_issues = source_inventory(report_dir).get("issues", [])
    facts["coverage"] = {"issues": [*inventory["coverage"]["issues"],
                                    *source_issues],
                         "theme": theme_info,
                         "parsed_pages": inventory["coverage"]["parsed_pages"],
                         "parsed_visuals": inventory["coverage"]["parsed_visuals"]}
    if inventory["visuals"]:
        rules["insight.no_duplicate_grain"] = {
            "comparison_contract": "vqs.insight-comparison/2",
            "visuals": inventory["visuals"]}
        rules["insight.no_cross_page_duplicate_grain"] = {
            "comparison_contract": "vqs.insight-comparison/2",
            "visuals": inventory["visuals"]}
    if inventory["layout"]:
        rules["layout.no_visual_overlap"] = {"visuals": inventory["layout"]}
    if inventory["page_bounds"]:
        rules["layout.visuals_within_page"] = {
            "pages": inventory["page_bounds"]}
    from vqs.visual.composition import composition_facts
    composition = composition_facts(found)
    if composition:
        rules["layout.composition"] = {"pages": composition}
    if inventory["trees"]:
        rules["chart.decomposition_tree_dimensions"] = {
            "trees": inventory["trees"]}
    if inventory["maps"]:
        rules["chart.map_location_binding"] = {"maps": inventory["maps"]}
        # CHT-03 governs bubble maps, not choropleth Shape/Filled Maps.
        # An unsupported map's missing bubble labels is not a defect.
        bubble_maps = [m for m in inventory["maps"]
                       if m["type"].casefold() == "map"]
        if bubble_maps:
            rules["chart.map_location_labels"] = {"maps": [
                {"page": m["page"], "visual": m["visual"], "type": m["type"],
                 "labels_shown": m["labels_shown"], "heatmap": m["heatmap"]}
                for m in bubble_maps]}
    if resolved_model is not None:
        formats = _measure_formats(resolved_model)
        readings = [{"measure": ref["measure"],
                     "unit": _unit_of(_format_of(formats, ref["measure"])),
                     "page": ref["page"]} for ref in unit_refs]
        if readings:
            facts["rules"]["encoding.metric_unit_consistency"] = {"readings": readings}
        # R6-DEC-01: stable order across equal labels; scoped
        # identity rides the wire so consumers keep every actual.
        ordered = sorted(bindings, key=lambda item: (
            item["query_ref"], item.get("page", ""),
            item.get("visual", ""), item.get("role", ""),
            item.get("projection", 0)))
        emitted = []
        for item in ordered:
            entry = {"query_ref": item["query_ref"]}
            for key in ("kind", "entity", "property", "function",
                        "actual_unknown", "page", "visual", "role",
                        "projection", "query_ref_missing"):
                if key in item:
                    entry[key] = item[key]
            emitted.append(entry)
        facts["models"] = [{"model_dir": resolved_model,
                            "bindings": emitted}]
    return facts
