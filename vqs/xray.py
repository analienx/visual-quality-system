"""Fast, low-noise whole-report PBIR X-ray for frontier AI agents.

Reads a PBIR report once (plus optional sibling TMDL formats and optional
baseline report) and returns a compact, deterministic structural map:
1. Per-page layout overview (canvas size, outer margins, fractional positions,
   visible overlaps, off-canvas visuals, header style, KPI row summary).
2. Cross-page style drift (outer margins, headers, KPI rows, container border
   radii, container padding, chart valueAxis gridlineStyle).
3. Cross-page semantic color observations (same-value color conflicts, unpinned
   shared-dimension inversion risks, multi-color single-series bar/column charts).
4. Table/matrix width utilization (wide containers pinned to ``fitToContent``).
5. Low-noise G0 spacing findings, TMDL measure-format contradictions,
   and optional baseline diff (exact ``changed_pages`` for targeted recapture).

VQS X-ray is a computational design intelligence layer, not a design authority:
it surfaces whole-report facts so the calling agent can make informed visual
decisions, and never replaces Desktop render inspection or live DAX parity.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any

from .capture_plan import is_link_or_junction
from .pbir import (
    SOURCE_EXTENSIONS,
    is_visual_group,
    read_report_files,
    resolve_visual_canvas_geometry,
    source_digest,
    source_inventory,
)
from .pbix import accepts_pbix
from .source_paths import resolve_project_input
from .visual.composition import composition_facts
from .visual.spacing_audit import _audit_composition, _load_tmdl_measure_formats

SCHEMA = "vqs.xray/1"

_DECORATIVE_TYPES = frozenset({
    "shape", "basicshape", "line", "image", "rectangle", "ellipse", "visualgroup",
})
_KPI_CARD_TYPES = frozenset({"card", "cardvisual", "kpi", "newcard"})
# A gridline is more than its style: "solid" without the usual transparency is a harsh line.
_GRIDLINE_LOOK = ("gridlineTransparency", "gridlineThickness", "gridlineColor")
_CARTESIAN_GRID_TYPES = frozenset({
    "clusteredbarchart", "clusteredcolumnchart", "barchart", "columnchart",
    "stackedbarchart", "stackedcolumnchart", "hundredpercentstackedbarchart",
    "hundredpercentstackedcolumnchart", "linechart", "areachart",
    "stackedareachart", "lineclusteredcolumncombochart", "linestackedcolumncombochart",
})
_SINGLE_SERIES_BAR_TYPES = frozenset({
    "clusteredbarchart", "clusteredcolumnchart", "barchart", "columnchart",
})
_COLOR_AUDIT_TYPES = _CARTESIAN_GRID_TYPES | frozenset({
    "donutchart", "piechart", "waterfallchart", "funnel", "treemap",
})
_TABLE_TYPES = frozenset({"pivottable", "tableex", "table", "matrix"})
_BAR_TYPES = frozenset({
    "clusteredbarchart", "clusteredcolumnchart", "barchart", "columnchart",
    "stackedbarchart", "stackedcolumnchart", "hundredpercentstackedbarchart",
    "hundredpercentstackedcolumnchart",
})
_NON_FATAL_ISSUE_RULES = frozenset({"legacy_pages_index"})
_LABEL_PROPS = {"inconsistent_precision": "labelPrecision",
                "inconsistent_display_units": "labelDisplayUnits"}

LIMITATIONS: tuple[str, ...] = (
    "Static PBIR/TMDL observations only: cannot see rendered text clipping, visual hierarchy, chart-type fitness, or live DAX values.",
    "No static alerts means no detected structural anomalies, never that a report is well-designed or G2/G4/G6 accepted.",
    "Always inspect rendered Power BI Desktop screenshots to drive design decisions, then run `vqs gate --baseline` before finishing.",
)


def _finite(val: Any) -> bool:
    return type(val) in (int, float) and math.isfinite(val)


def _literal_value(node: Any) -> Any:
    """Unwrap a PBIR ``{'expr': {'Literal': {'Value': ...}}}`` node."""
    if not isinstance(node, Mapping):
        return None
    expr = node.get("expr")
    if not isinstance(expr, Mapping):
        return None
    lit = expr.get("Literal")
    if not isinstance(lit, Mapping):
        return None
    return lit.get("Value")


def _parse_pbi_num(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
        return float(raw)
    if not isinstance(raw, str):
        return None
    s = raw.strip().strip("'\"")
    if s.endswith(("D", "L", "M", "d", "l", "m")):
        s = s[:-1]
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _parse_pbi_bool(raw: Any) -> bool | None:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    return None


def _parse_pbi_str(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1]
    return s


def _extract_color_token(color_prop: Any, theme_colors: list[str]) -> str | None:
    """Normalize solid color expression to canonical hex or ThemeColor token."""
    if not isinstance(color_prop, Mapping):
        return None
    solid = color_prop.get("solid")
    if not isinstance(solid, Mapping):
        return None
    color = solid.get("color")
    if not isinstance(color, Mapping):
        return None
    expr = color.get("expr")
    if not isinstance(expr, Mapping):
        return None
    lit = expr.get("Literal")
    if isinstance(lit, Mapping) and isinstance(lit.get("Value"), str):
        val = _parse_pbi_str(lit["Value"])
        return val.upper() if val else None
    tdc = expr.get("ThemeDataColor")
    if isinstance(tdc, Mapping):
        cid = tdc.get("ColorId")
        pct = tdc.get("Percent", 0)
        if isinstance(cid, int) and not isinstance(cid, bool):
            # Power BI ThemeDataColor ColorId=2 maps to dataColors[0], 3->[1], ...
            idx = cid - 2
            pct_f = float(pct) if _finite(pct) else 0.0
            if 0 <= idx < len(theme_colors) and abs(pct_f) < 1e-6:
                return f"{theme_colors[idx].upper()} (Theme#{cid})"
            if abs(pct_f) < 1e-6:
                return f"Theme#{cid}"
            return f"Theme#{cid}({pct_f:+.2f})"
    return None


def _load_theme_data_colors(report_root: Path, report_doc: Mapping[str, Any] | None) -> list[str]:
    """Read active custom theme dataColors list if safely contained inside RegisteredResources."""
    if not isinstance(report_doc, Mapping):
        return []
    tc = report_doc.get("themeCollection")
    if not isinstance(tc, Mapping):
        return []
    custom = tc.get("customTheme")
    if not isinstance(custom, Mapping):
        return []
    tname = custom.get("name")
    if not isinstance(tname, str) or not tname.strip():
        return []
    # Reject traversal or path separators before resolving on disk.
    if "/" in tname or "\\" in tname or ".." in Path(tname).parts:
        return []
    report_resolved = report_root.resolve()
    static_dir = report_root / "StaticResources"
    raw_res_dir = static_dir / "RegisteredResources"
    if is_link_or_junction(static_dir) or is_link_or_junction(raw_res_dir):
        return []
    try:
        res_dir = raw_res_dir.resolve()
    except OSError:
        return []
    if not res_dir.is_relative_to(report_resolved) or not res_dir.is_dir():
        return []
    raw_candidate = res_dir / tname
    if is_link_or_junction(raw_candidate):
        return []
    try:
        candidate = raw_candidate.resolve()
    except OSError:
        return []
    if not candidate.is_relative_to(res_dir) or not candidate.is_file():
        return []
    try:
        data = json.loads(candidate.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    colors = data.get("dataColors")
    if isinstance(colors, list):
        return [str(c).strip() for c in colors if isinstance(c, str) and c.strip()]
    return []


def _first_issue(issues: list) -> str:
    """': rule (where: detail)' for the first blocking reader issue, or ''."""
    if not issues:
        return ""
    first = issues[0]
    where = first.get("path") or first.get("page") or ""
    detail = first.get("missing") or first.get("schema") or first.get("detail") or ""
    extra = ", ".join(str(x) for x in (where, detail) if x)
    more = f" (+{len(issues) - 1} more)" if len(issues) > 1 else ""
    return f": {first.get('rule')}" + (f" ({extra})"[:240] if extra else "") + more


def _off_canvas(pos: Any, width: Any, height: Any) -> bool:
    """Finite geometry lying (partly) outside a finite canvas; malformed input is not excused."""
    if not (isinstance(pos, Mapping) and _finite(width) and _finite(height)
            and all(_finite(pos.get(k)) for k in ("x", "y", "width", "height"))):
        return False
    x, y, w, h = (float(pos[k]) for k in ("x", "y", "width", "height"))
    # Desktop saves edges such as 1280.08 on a 1280 px page: under a pixel is rounding.
    return x < 0 or y < 0 or x + w > float(width) + 1 or y + h > float(height) + 1


def _at(doc: Any, pointer: str) -> Any:
    """Value at a JSON pointer (``/a/0/b``), or None when any step is missing."""
    node = doc
    for step in pointer.split("/")[1:]:
        if isinstance(node, list) and step.isdigit() and int(step) < len(node):
            node = node[int(step)]
        elif isinstance(node, Mapping) and step in node:
            node = node[step]
        else:
            return None
    return node


def _literal_fix(vdoc: Any, page: str, visual: str, pointer: str, value: str) -> list[dict[str, Any]] | None:
    """One replace op on an existing PBIR literal, or None when it is absent."""
    old = _at(vdoc, pointer)
    if not isinstance(old, str) or old == value:
        return None
    return [{"file": f"definition/pages/{page}/visuals/{visual}/visual.json",
             "op": "replace", "pointer": pointer, "from": old, "to": value}]


def _number_literal(value: float, like: str) -> str:
    """PBIR numeric literal in the existing literal's type suffix (``0L``/``0D``)."""
    suffix = like[-1] if like[-1:] in ("D", "L", "M") else "D"
    text = str(int(value)) if float(value).is_integer() else repr(float(value))
    return text + suffix


_KPI_FILL = "/visual/visualContainerObjects/background/0/properties/color/solid/color/expr/Literal/Value"
_KPI_FILL_SHOW = "/visual/visualContainerObjects/background/0/properties/show/expr/Literal/Value"
_AXIS_START = "/visual/objects/valueAxis/0/properties/start/expr/Literal/Value"
_TABLE_ADJUST = "/visual/objects/columnHeaders/0/properties/columnAdjustment/expr/Literal/Value"


def _visual_title(vdoc: Mapping[str, Any]) -> str | None:
    vis = vdoc.get("visual")
    if not isinstance(vis, Mapping):
        return None
    vco = vis.get("visualContainerObjects")
    if not isinstance(vco, Mapping):
        return None
    titles = vco.get("title")
    if not isinstance(titles, list):
        return None
    for entry in titles:
        if not isinstance(entry, Mapping):
            continue
        props = entry.get("properties")
        if not isinstance(props, Mapping):
            continue
        txt = _parse_pbi_str(_literal_value(props.get("text")))
        if txt:
            return txt
    return None


def _extract_textbox_summary(vdoc: Mapping[str, Any]) -> dict[str, Any]:
    vis = vdoc.get("visual")
    objs = vis.get("objects") if isinstance(vis, Mapping) else None
    gens = objs.get("general") if isinstance(objs, Mapping) else None
    paragraphs: list[dict[str, Any]] = []
    if isinstance(gens, list):
        for g in gens:
            if not isinstance(g, Mapping):
                continue
            props = g.get("properties")
            if not isinstance(props, Mapping):
                continue
            plist = props.get("paragraphs")
            if not isinstance(plist, list):
                continue
            for p in plist:
                if not isinstance(p, Mapping):
                    continue
                runs = p.get("textRuns")
                if not isinstance(runs, list):
                    continue
                text = "".join(
                    str(r.get("value", "")) for r in runs if isinstance(r, Mapping)
                ).strip()
                sizes = [
                    r.get("textStyle", {}).get("fontSize")
                    for r in runs
                    if isinstance(r, Mapping) and isinstance(r.get("textStyle"), Mapping)
                    and r["textStyle"].get("fontSize")
                ]
                if text:
                    paragraphs.append({"text": text[:100], "font_size": sizes[0] if sizes else None})
    return {"paragraph_count": len(paragraphs), "paragraphs": paragraphs}


def _extract_primary_category_field(vdoc: Mapping[str, Any]) -> tuple[str | None, bool]:
    """Return (primary category/legend field 'Entity.Property', has_series_split)."""
    vis = vdoc.get("visual")
    if not isinstance(vis, Mapping):
        return None, False
    q = vis.get("query")
    if not isinstance(q, Mapping):
        return None, False
    qs = q.get("queryState")
    if not isinstance(qs, Mapping):
        return None, False

    has_series = False
    for split_bucket in ("Series", "Legend"):
        blk = qs.get(split_bucket)
        if isinstance(blk, Mapping) and isinstance(blk.get("projections"), list) and blk["projections"]:
            has_series = True

    for bucket in ("Category", "Legend", "Series", "Rows"):
        blk = qs.get(bucket)
        if not isinstance(blk, Mapping):
            continue
        projs = blk.get("projections")
        if not isinstance(projs, list) or not projs:
            continue
        first = projs[0]
        if not isinstance(first, Mapping):
            continue
        field = first.get("field")
        if not isinstance(field, Mapping):
            continue
        for kind in ("Column", "HierarchyLevel"):
            node = field.get(kind)
            if isinstance(node, Mapping):
                prop = node.get("Property") or node.get("Level")
                expr = node.get("Expression")
                if isinstance(expr, Mapping):
                    sref = expr.get("SourceRef")
                    if not isinstance(sref, Mapping) and isinstance(expr.get("Hierarchy"), Mapping):
                        hexpr = expr["Hierarchy"].get("Expression")
                        if isinstance(hexpr, Mapping):
                            sref = hexpr.get("SourceRef")
                    entity = sref.get("Entity") if isinstance(sref, Mapping) else None
                    if isinstance(entity, str) and isinstance(prop, str):
                        return f"{entity}.{prop}", has_series
    return None, has_series


def _extract_datapoint_colors(
    vdoc: Mapping[str, Any], theme_colors: list[str],
) -> tuple[dict[tuple[str, str], str], list[str]]:
    """Extract explicit per-value (Entity.Property, literal) -> color and all fill colors."""
    vis = vdoc.get("visual")
    if not isinstance(vis, Mapping):
        return {}, []
    objs = vis.get("objects")
    if not isinstance(objs, Mapping):
        return {}, []
    dps = objs.get("dataPoint")
    if not isinstance(dps, list):
        return {}, []

    by_value: dict[tuple[str, str], str] = {}
    distinct_fills: list[str] = []
    for entry in dps:
        if not isinstance(entry, Mapping):
            continue
        props = entry.get("properties")
        if not isinstance(props, Mapping):
            continue
        fill_tok = _extract_color_token(props.get("fill"), theme_colors)
        if fill_tok is None:
            continue
        if fill_tok not in distinct_fills:
            distinct_fills.append(fill_tok)
        selector = entry.get("selector")
        if not isinstance(selector, Mapping):
            continue
        sdata = selector.get("data")
        if not isinstance(sdata, list):
            continue
        for sd in sdata:
            if not isinstance(sd, Mapping):
                continue
            scope = sd.get("scopeId")
            if not isinstance(scope, Mapping):
                continue
            comp = scope.get("Comparison")
            if not isinstance(comp, Mapping):
                continue
            left = comp.get("Left")
            right = comp.get("Right")
            if not isinstance(left, Mapping) or not isinstance(right, Mapping):
                continue
            col = left.get("Column")
            lit = right.get("Literal")
            if not isinstance(col, Mapping) or not isinstance(lit, Mapping):
                continue
            expr = col.get("Expression")
            sref = expr.get("SourceRef") if isinstance(expr, Mapping) else None
            entity = sref.get("Entity") if isinstance(sref, Mapping) else None
            prop = col.get("Property")
            val = _parse_pbi_str(lit.get("Value"))
            if isinstance(entity, str) and isinstance(prop, str) and val is not None:
                by_value[(f"{entity}.{prop}", val)] = fill_tok
    return by_value, distinct_fills


def _extract_page_fingerprints(read_data: Mapping[str, Any]) -> tuple[str, dict[str, str]]:
    """Compute global fingerprint (non-page files) and per-page fingerprints."""
    files = read_data.get("files") or {}
    global_items: list[tuple[str, str | None]] = []
    by_page: dict[str, list[tuple[str, str | None]]] = defaultdict(list)

    for rel, digest in sorted(files.items()):
        if rel.startswith("definition/pages/"):
            rest = rel[len("definition/pages/"):]
            if "/" in rest:
                pid = rest.split("/", 1)[0]
                by_page[pid].append((rel, digest))
                continue
        global_items.append((rel, digest))

    g_hash = hashlib.sha256(json.dumps(global_items, separators=(",", ":")).encode("utf-8")).hexdigest()
    p_hashes: dict[str, str] = {}
    for pid in read_data.get("order") or sorted(by_page):
        items = by_page.get(pid, [])
        p_hashes[pid] = hashlib.sha256(
            json.dumps({"global": g_hash, "files": items}, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        ).hexdigest()
    return g_hash, p_hashes


def _model_source_digest(inv: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Hash referenced semantic model source files (excluding .pbi) from source_inventory."""
    model_dir_raw = inv.get("model_dir")
    if not isinstance(model_dir_raw, str) or not model_dir_raw:
        return None, None
    model_dir = Path(model_dir_raw)
    if not model_dir.is_dir():
        return None, f"referenced model directory missing: {model_dir_raw}"
    h = hashlib.sha256()
    for path in sorted(
        model_dir.rglob("*"),
        key=lambda p: (PureWindowsPath(p.relative_to(model_dir).as_posix()), p.relative_to(model_dir).as_posix()),
    ):
        if not path.is_file() or is_link_or_junction(path):
            continue
        rel = path.relative_to(model_dir)
        if ".pbi" in rel.parts or path.suffix.lower() not in SOURCE_EXTENSIONS:
            continue
        try:
            content = path.read_bytes()
        except OSError as exc:
            return None, f"model file unreadable ({rel.as_posix()}): {exc}"
        h.update(rel.as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(content)
        h.update(b"\0")
    return h.hexdigest(), None


def _is_tooltip_page(pdoc: Mapping[str, Any]) -> bool:
    if isinstance(pdoc.get("type"), str) and pdoc["type"].strip().casefold() == "tooltip":
        return True
    pb = pdoc.get("pageBinding")
    return (
        isinstance(pb, Mapping)
        and isinstance(pb.get("type"), str)
        and pb["type"].strip().casefold() == "tooltip"
    )


def _diff_against_baseline(
    current_report: Path,
    current_read: Mapping[str, Any],
    baseline_report: Path,
) -> dict[str, Any]:
    """Compare current report + referenced model against baseline to list pages needing recapture."""
    from vqs.reach import reach

    base_read = read_report_files(baseline_report)
    base_fatal = [
        i for i in (base_read.get("issues") or [])
        if isinstance(i, Mapping) and i.get("rule") not in _NON_FATAL_ISSUE_RULES
    ]
    if base_fatal or not base_read.get("pages"):
        return {"error": "baseline report unreadable or missing valid pages"}

    cur_inv = source_inventory(current_report)
    base_inv = source_inventory(baseline_report)
    # Fail closed on unreadable source files or broken byPath model references;
    # allow report-only folders with no local byPath model (recorded transparently).
    for side_label, inv in (("current", cur_inv), ("baseline", base_inv)):
        for issue in inv.get("issues") or []:
            rule = issue.get("rule") if isinstance(issue, Mapping) else None
            detail = str(issue.get("detail", "")) if isinstance(issue, Mapping) else ""
            if rule == "source_file_unreadable":
                return {"error": f"{side_label} source file unreadable: {detail}"}
            if rule == "model_reference_unresolved" and "has no datasetReference.byPath" not in detail:
                return {"error": f"{side_label} referenced semantic model unresolved: {detail}"}

    cur_model_digest, cur_merr = _model_source_digest(cur_inv)
    if cur_merr:
        return {"error": cur_merr}
    base_model_digest, base_merr = _model_source_digest(base_inv)
    if base_merr:
        return {"error": base_merr}

    model_changed = cur_model_digest != base_model_digest
    model_scope = (
        "local_tmdl_compared"
        if (cur_model_digest is not None or base_model_digest is not None)
        else "no_local_model"
    )
    cur_g, cur_pages = _extract_page_fingerprints(current_read)
    base_g, base_pages = _extract_page_fingerprints(base_read)
    # Only formulas changed: the pages that can show them, and no others. Anything unsure means every page.
    found = reach(baseline_report, base_inv.get("model_dir"), current_report, cur_inv.get("model_dir"))
    reached = {page for places in found["visuals"].values() for page, _ in places} if found and found["every"] is None else set()
    global_changed = (cur_g != base_g) or bool(found and found["every"])

    cur_order = list(current_read.get("order") or sorted(cur_pages))
    base_set = set(base_pages)
    cur_set = set(cur_pages)

    added = [p for p in cur_order if p not in base_set]
    removed = sorted(base_set - cur_set)
    changed: list[str] = []
    unchanged: list[str] = []
    for p in cur_order:
        if p not in base_set:
            continue
        if global_changed or p in reached or cur_pages.get(p) != base_pages.get(p):
            changed.append(p)
        else:
            unchanged.append(p)
    recapture = added + changed
    return {
        "baseline_source_sha256": str(base_inv["digest"]),
        "model_scope": model_scope,
        "model_changed": model_changed,
        **({"every_page_because": found["every"]} if found and found["every"] else {}),
        "global_changed": global_changed,
        "added_pages": added,
        "removed_pages": removed,
        "changed_pages": changed,
        "unchanged_pages": unchanged,
        "recommended_recapture_pages": recapture,
    }


def _finite_or(*values: Any) -> float | None:
    return next((float(v) for v in values if _finite(v)), None)


def _bound(vis: Mapping) -> bool:
    """True when the visual shows data fields (any query projection)."""
    qs = (vis.get("query") or {}).get("queryState") if isinstance(vis.get("query"), Mapping) else None
    return isinstance(qs, Mapping) and any(
        isinstance(b, Mapping) and isinstance(b.get("projections"), list) and b["projections"]
        for b in qs.values())


def _check_overlaps_canvas(rects: list[tuple[str, float, float, float, float]],
                           layers: Mapping[str, tuple[float | None, bool]] | None = None) -> list[dict[str, Any]]:
    """Visible overlaps. Like the gate's layout.no_visual_overlap, a field-less visual
    behind (lower z) another that it fully contains is a background panel, not an overlap."""
    layers = layers or {}

    def background(back, front) -> bool:
        (bz, bound), (fz, _) = layers.get(back[0], (None, True)), layers.get(front[0], (None, True))
        return (not bound and bz is not None and fz is not None and bz < fz
                and back[1] <= front[1] and back[2] <= front[2] and back[3] >= front[3] and back[4] >= front[4])

    hits: list[dict[str, Any]] = []
    for i in range(len(rects)):
        id1, x1a, y1a, x1b, y1b = rects[i]
        for j in range(i + 1, len(rects)):
            id2, x2a, y2a, x2b, y2b = rects[j]
            ox = min(x1b, x2b) - max(x1a, x2a)
            oy = min(y1b, y2b) - max(y1a, y2a)
            if ox > 0.5 and oy > 0.5 and not (background(rects[i], rects[j]) or background(rects[j], rects[i])):
                hits.append({
                    "visual_a": id1,
                    "visual_b": id2,
                    "overlap_w_px": round(ox, 1),
                    "overlap_h_px": round(oy, 1),
                })
    return hits


@accepts_pbix("report", "baseline", blocked=lambda reason: {
    "schema": SCHEMA, "tool": "vqs.xray", "verdict": "blocked", "status": "blocked", "reason": reason,
    "limitations": list(LIMITATIONS)})
def xray_report(
    report: str | Path,
    *,
    baseline: str | Path | None = None,
    style_rows: bool = False,
) -> dict[str, Any]:
    """Run deterministic, single-read whole-report X-ray on a PBIP or *.Report folder.

    ``style_rows`` adds ``style_by_visual``: which visual produced each cross-page style
    value, so ``vqs set --apply`` can turn a drift finding into exact edits.
    """
    try:
        resolved_report, _model_path = resolve_project_input(report, None)
        report_path = Path(resolved_report)
    except ValueError as exc:
        return {
            "schema": SCHEMA,
            "tool": "vqs.xray",
            "verdict": "blocked",
            "status": "blocked",
            "reason": str(exc),
            "limitations": list(LIMITATIONS),
        }

    before_digest = source_digest(report_path)
    read_data = read_report_files(report_path)
    issues = read_data.get("issues") or []
    fatal = [
        i for i in issues
        if isinstance(i, Mapping) and i.get("rule") not in _NON_FATAL_ISSUE_RULES
    ]
    if fatal or not read_data.get("pages"):
        return {
            "schema": SCHEMA,
            "tool": "vqs.xray",
            "verdict": "blocked",
            "status": "blocked",
            "source_sha256": before_digest,
            "source_issues": issues,
            "reason": "report unreadable or missing valid pages" + _first_issue(fatal),
            "limitations": list(LIMITATIONS),
        }

    local_formats = _load_tmdl_measure_formats(report_path)
    after_digest = source_digest(report_path)
    if after_digest != before_digest:
        return {
            "schema": SCHEMA,
            "tool": "vqs.xray",
            "verdict": "blocked",
            "status": "blocked",
            "source_sha256": before_digest,
            "reason": "report changed during xray read",
            "limitations": list(LIMITATIONS),
        }

    report_doc = read_data.get("report")
    theme_colors = _load_theme_data_colors(report_path, report_doc)
    pages_docs: dict[str, dict[str, Any]] = read_data["pages"]
    visuals_docs: dict[tuple[str, str], dict[str, Any]] = read_data["visuals"]
    order: list[str] = read_data["order"] or sorted(pages_docs)

    # 1. Reuse already-parsed PBIR data for low-noise spacing audit (zero extra reads!).
    # Off-canvas visuals are reported below as hard issues; their spacing is meaningless
    # and would otherwise make the whole spacing audit unmeasurable.
    comp_pages = []
    for page in composition_facts(read_data):
        placed = [v for v in page.get("visuals") or []
                  if not _off_canvas(v.get("position"), page.get("width"), page.get("height"))]
        comp_pages.append({**page, "visuals": placed, "edges_unknown": len(placed) < len(page.get("visuals") or [])})
    spacing_res = _audit_composition(comp_pages, before_digest, local_formats)

    # 2. Per-page structural + style + color + table extraction.
    geometry_errors: list[dict[str, Any]] = []
    page_summaries: list[dict[str, Any]] = []
    margin_by_page: dict[str, dict[str, float]] = {}
    header_modes: dict[str, str] = {}
    title_sizes_by_page: dict[str, str] = {}
    slicer_y_by_page: dict[str, set[float]] = defaultdict(set)
    slicer_h_by_page: dict[str, set[float]] = defaultdict(set)
    kpi_y_by_page: dict[str, set[float]] = defaultdict(set)
    kpi_h_by_page: dict[str, set[float]] = defaultdict(set)
    kpi_bold_by_page: dict[str, set[str]] = defaultdict(set)
    radii_by_role_page: dict[str, dict[str, set[float]]] = defaultdict(lambda: defaultdict(set))
    style_by_visual: list[dict[str, Any]] = []
    padding_by_role_page: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    gridline_by_page: dict[str, set[str]] = defaultdict(set)

    # Color audit accumulators
    pinned_field_values: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    pinned_fields: dict[str, set[str]] = defaultdict(set)
    unpinned_bound_visuals: list[dict[str, Any]] = []
    multi_color_bars: list[dict[str, Any]] = []
    table_alerts: list[dict[str, Any]] = []
    truncated_bars: list[dict[str, Any]] = []
    kpi_fill_outliers: list[dict[str, Any]] = []

    for pid in order:
        pdoc = pages_docs.get(pid) or {}
        dname = pdoc.get("displayName") if isinstance(pdoc.get("displayName"), str) else pid
        raw_w = pdoc.get("width")
        raw_h = pdoc.get("height")
        if not (_finite(raw_w) and _finite(raw_h) and float(raw_w) > 0 and float(raw_h) > 0):
            geometry_errors.append({"page_id": pid, "visual_id": None, "error": "page_canvas_invalid"})
            continue
        cw = float(raw_w)
        ch = float(raw_h)
        is_tooltip = _is_tooltip_page(pdoc)

        page_visuals = {
            vid: vdoc for (p, vid), vdoc in visuals_docs.items() if p == pid
        }

        visible_count = 0
        hidden_count = 0
        visible_rects: list[tuple[str, float, float, float, float]] = []
        layers: dict[str, tuple[float | None, bool]] = {}
        fractional: list[dict[str, Any]] = []
        off_canvas: list[dict[str, Any]] = []
        top_textboxes: list[dict[str, Any]] = []
        slicers: list[dict[str, Any]] = []
        kpi_cards: list[dict[str, Any]] = []

        for vid, vdoc in sorted(page_visuals.items()):
            geom = resolve_visual_canvas_geometry(page_visuals, vid)
            if geom.get("error") is not None:
                geometry_errors.append({"page_id": pid, "visual_id": vid, "error": geom["error"]})
                continue
            if is_visual_group(vdoc):
                continue
            if geom.get("effective_hidden"):
                hidden_count += 1
                continue
            visible_count += 1
            cpos = geom.get("canvas_position")
            if not isinstance(cpos, Mapping):
                geometry_errors.append({"page_id": pid, "visual_id": vid, "error": "canvas_position_missing"})
                continue
            vis = vdoc.get("visual") if isinstance(vdoc.get("visual"), Mapping) else {}
            vtype = str(vis.get("visualType") or "unknown")
            vlow = vtype.casefold()
            vtitle = _visual_title(vdoc)

            x = float(cpos["x"])
            y = float(cpos["y"])
            w = float(cpos["width"])
            h = float(cpos["height"])
            # Fractional coordinate check
            bad_coords = {
                k: round(float(cpos[k]), 3)
                for k in ("x", "y", "width", "height")
                if _finite(cpos.get(k)) and not float(cpos[k]).is_integer()
            }
            if bad_coords:
                fractional.append({"visual_id": vid, "title": vtitle, "coords": bad_coords})
            # Off-canvas check
            if x < -0.5 or y < -0.5 or x + w > cw + 0.5 or y + h > ch + 0.5:
                off_canvas.append({
                    "visual_id": vid, "title": vtitle,
                    "bounds": [round(x, 1), round(y, 1), round(x + w, 1), round(y + h, 1)],
                })
            if vlow not in _DECORATIVE_TYPES:
                visible_rects.append((vid, x, y, x + w, y + h))
                pos = vdoc.get("position") if isinstance(vdoc.get("position"), Mapping) else {}
                layers[vid] = (_finite_or(cpos.get("z"), pos.get("z")), _bound(vis))

            # Style properties (border radius, container padding)
            vco = vis.get("visualContainerObjects") if isinstance(vis.get("visualContainerObjects"), Mapping) else {}
            objs = vis.get("objects") if isinstance(vis.get("objects"), Mapping) else {}

            role_bucket = (
                "card" if vlow in _KPI_CARD_TYPES
                else "multi_row_card" if vlow in {"multirowcard", "multirowcardvisual"}
                else "table" if vlow in _TABLE_TYPES
                else "slicer" if vlow == "slicer"
                else "textbox" if vlow == "textbox"
                else "chart" if vlow not in _DECORATIVE_TYPES
                else "decorative"
            )

            border_list = vco.get("border") if isinstance(vco.get("border"), list) else []
            if not is_tooltip and border_list and isinstance(border_list[0], Mapping):
                bprops = border_list[0].get("properties")
                if isinstance(bprops, Mapping):
                    bshow = _parse_pbi_bool(_literal_value(bprops.get("show")))
                    brad = _parse_pbi_num(_literal_value(bprops.get("radius")))
                    if bshow is True and brad is not None and role_bucket in ("card", "chart", "table", "slicer"):
                        radii_by_role_page[role_bucket][pid].add(round(brad, 1))
                        style_by_visual.append({"dimension": f"border_radius_{role_bucket}_px", "page": pid,
                                                "visual": vid, "value": round(brad, 1)})

            pad_list = vco.get("padding") if isinstance(vco.get("padding"), list) else []
            if not is_tooltip and role_bucket in ("chart", "table", "multi_row_card"):
                if pad_list and isinstance(pad_list[0], Mapping) and isinstance(pad_list[0].get("properties"), Mapping):
                    pprops = pad_list[0]["properties"]
                    sides = tuple(
                        _parse_pbi_num(_literal_value(pprops.get(s)))
                        for s in ("top", "right", "bottom", "left")
                    )
                    if any(s is not None for s in sides):
                        pad_value = ",".join(str(int(s)) if s is not None and s.is_integer() else str(s) for s in sides)
                    else:
                        pad_value = "unset"
                else:
                    pad_value = "unset"
                padding_by_role_page[role_bucket][pid].add(pad_value)
                style_by_visual.append({"dimension": f"container_padding_{role_bucket}", "page": pid,
                                        "visual": vid, "value": pad_value})

            # Header textboxes (proportional top 16% of canvas height, works on 720p and 1080p+)
            if vlow == "textbox" and y <= ch * 0.16:
                tb_info = _extract_textbox_summary(vdoc)
                top_textboxes.append({
                    "visual_id": vid, "y": round(y, 1), "height": round(h, 1), **tb_info,
                })

            # Slicers
            if vlow == "slicer":
                slicers.append({"visual_id": vid, "y": round(y, 1), "width": round(w, 1), "height": round(h, 1)})
                if not is_tooltip:
                    slicer_y_by_page[pid].add(round(y, 1))
                    slicer_h_by_page[pid].add(round(h, 1))

            # KPI cards (proportional top 30% of canvas height, works on 720p and 1080p+)
            if vlow in _KPI_CARD_TYPES and y <= ch * 0.30:
                bold_state = "unset"
                lbls = objs.get("labels") if isinstance(objs.get("labels"), list) else []
                if lbls and isinstance(lbls[0], Mapping) and isinstance(lbls[0].get("properties"), Mapping):
                    bval = _parse_pbi_bool(_literal_value(lbls[0]["properties"].get("bold")))
                    if bval is True:
                        bold_state = "bold"
                    elif bval is False:
                        bold_state = "normal"
                fill_show = _parse_pbi_bool(_at(vdoc, _KPI_FILL_SHOW))
                fill_raw = _parse_pbi_str(_at(vdoc, _KPI_FILL))
                fill = ("transparent" if fill_show is False
                        else fill_raw.upper() if fill_raw else "default")
                kpi_cards.append({"visual_id": vid, "x": round(x, 1), "y": round(y, 1), "height": round(h, 1),
                                  "bold": bold_state, "fill": fill})
                if not is_tooltip:
                    kpi_y_by_page[pid].add(round(y, 1))
                    kpi_h_by_page[pid].add(round(h, 1))
                    kpi_bold_by_page[pid].add(bold_state)
                    style_by_visual.append({"dimension": "kpi_label_weight", "page": pid, "visual": vid,
                                            "value": bold_state})

            # Chart gridlines (cartesian charts)
            if not is_tooltip and vlow in _CARTESIAN_GRID_TYPES:
                va_list = objs.get("valueAxis") if isinstance(objs.get("valueAxis"), list) else []
                gstyle, vprops = "default(dotted)", {}
                if va_list and isinstance(va_list[0], Mapping) and isinstance(va_list[0].get("properties"), Mapping):
                    vprops = va_list[0]["properties"]
                    gshow = _parse_pbi_bool(_literal_value(vprops.get("gridlineShow")))
                    gs_raw = _parse_pbi_str(_literal_value(vprops.get("gridlineStyle")))
                    if gshow is False:
                        gstyle = "hidden"
                    elif gs_raw:
                        gstyle = gs_raw.lower()
                gridline_by_page[pid].add(gstyle)
                style_by_visual.append({"dimension": "chart_gridline_style", "page": pid, "visual": vid,
                                        "value": gstyle, "look": {k: vprops[k] for k in _GRIDLINE_LOOK if k in vprops}})

            # Bars encode length from zero: an explicit non-zero start exaggerates differences.
            if vlow in _BAR_TYPES:
                start = _parse_pbi_num(_at(vdoc, _AXIS_START))
                if start is not None and start > 0:
                    truncated_bars.append({
                        "page_id": pid, "visual_id": vid, "title": vtitle, "visual_type": vtype,
                        "start": start,
                        "hint": f"{vtype} value axis starts at {start:g}, so bar lengths overstate differences."})

            # Semantic color audit
            if vlow in _COLOR_AUDIT_TYPES:
                cat_field, has_series = _extract_primary_category_field(vdoc)
                by_val, distinct_fills = _extract_datapoint_colors(vdoc, theme_colors)
                for (fld, lit_val), tok in by_val.items():
                    pinned_field_values[(fld, lit_val)].append({
                        "page_id": pid, "display_name": dname, "visual_id": vid,
                        "title": vtitle, "color": tok,
                    })
                    pinned_fields[fld].add(f"{pid}:{vid}")
                if cat_field and not by_val and (vlow in {"donutchart", "piechart"} or has_series):
                    unpinned_bound_visuals.append({
                        "page_id": pid, "display_name": dname, "visual_id": vid,
                        "visual_type": vtype, "title": vtitle, "field": cat_field,
                    })
                # Colors shared by several bars encode a grouping the chart never names.
                shared = len(distinct_fills) >= 2 and len(by_val) > len(distinct_fills)
                if vlow in _SINGLE_SERIES_BAR_TYPES and not has_series and (len(distinct_fills) >= 4 or shared):
                    multi_color_bars.append({
                        "page_id": pid,
                        "display_name": dname,
                        "visual_id": vid,
                        "title": vtitle,
                        "field": cat_field,
                        "distinct_color_count": len(distinct_fills),
                        "colored_values": len(by_val),
                        "colors": distinct_fills[:8],
                        "hint": (
                            f"{len(by_val)} bars share {len(distinct_fills)} explicit colors, so color encodes a grouping "
                            "the chart does not label; add a legend or use one color."
                            if shared else
                            "Single-series bar/column chart assigns 4+ explicit colors across categories. "
                            "Verify whether those colors encode meaningful analytical distinctions or unintended visual noise."
                        ),
                    })

            # Table / matrix column utilization audit
            if vlow in _TABLE_TYPES:
                qs = vis.get("query", {}).get("queryState", {}) if isinstance(vis.get("query"), Mapping) else {}
                col_count = 0
                if isinstance(qs, Mapping):
                    for bucket in ("Rows", "Columns", "Values"):
                        blk = qs.get(bucket)
                        if isinstance(blk, Mapping) and isinstance(blk.get("projections"), list):
                            col_count += len(blk["projections"])
                ch_list = objs.get("columnHeaders") if isinstance(objs.get("columnHeaders"), list) else []
                col_adj = None
                if ch_list and isinstance(ch_list[0], Mapping) and isinstance(ch_list[0].get("properties"), Mapping):
                    col_adj = _parse_pbi_str(_literal_value(ch_list[0]["properties"].get("columnAdjustment")))
                if col_adj == "fitToContent" and w >= 480 and col_count <= 5:
                    table_alerts.append({
                        "page_id": pid,
                        "display_name": dname,
                        "visual_id": vid,
                        "title": vtitle,
                        "width_px": round(w, 1),
                        "projected_columns": col_count,
                        "column_adjustment": col_adj,
                        "hint": (
                            f"Wide {vtype} ({round(w)}px, {col_count} columns) uses columnAdjustment='fitToContent', "
                            "which often leaves empty right-hand dead space. Check rendered table and consider 'growToFit'."
                        ),
                    })

        # One KPI card filled differently from an otherwise uniform row reads as emphasis.
        if not is_tooltip and len(kpi_cards) >= 3:
            fills = [c["fill"] for c in kpi_cards]
            mode_fill = max(sorted(set(fills)), key=fills.count)
            odd = [c for c in kpi_cards if c["fill"] != mode_fill]
            if len(odd) == 1:
                card = odd[0]
                fix = (_literal_fix(page_visuals[card["visual_id"]], pid, card["visual_id"],
                                    _KPI_FILL, f"'{mode_fill}'")
                       if mode_fill.startswith("#") and card["fill"].startswith("#") else None)
                slot = sorted(kpi_cards, key=lambda c: (c.get("x") or 0, c["visual_id"])).index(card)
                kpi_fill_outliers.append({
                    "page_id": pid, "visual_id": card["visual_id"], "fill": card["fill"],
                    "row_fill": mode_fill, "fix": fix, "slot": slot,
                    "hint": (f"KPI card {card['visual_id']} fill {card['fill']} differs from the other "
                             f"{len(kpi_cards) - 1} cards ({mode_fill}); keep it only if the emphasis is meant.")})

        # Compute page outer margins & visible overlaps
        overlaps = _check_overlaps_canvas(visible_rects, layers)
        if visible_rects:
            margins = {
                "left": round(min(r[1] for r in visible_rects), 1),
                "top": round(min(r[2] for r in visible_rects), 1),
                "right": round(cw - max(r[3] for r in visible_rects), 1),
                "bottom": round(ch - max(r[4] for r in visible_rects), 1),
            }
            if not is_tooltip:
                margin_by_page[pid] = margins
        else:
            margins = {}

        # Header mode classification
        page_header_mode = (
            "split_boxes" if len(top_textboxes) >= 2
            else "single_box" if len(top_textboxes) == 1
            else "none"
        )
        page_title_size: str | None = None
        if top_textboxes:
            top_sorted = sorted(top_textboxes, key=lambda t: t["y"])
            first_paras = top_sorted[0].get("paragraphs") or []
            if first_paras and first_paras[0].get("font_size"):
                page_title_size = str(first_paras[0]["font_size"])
        if not is_tooltip:
            header_modes[pid] = page_header_mode
            if page_title_size is not None:
                title_sizes_by_page[pid] = page_title_size

        page_summaries.append({
            "page_id": pid,
            "display_name": dname,
            "page_type": "tooltip" if is_tooltip else "standard",
            "canvas": f"{int(cw)}x{int(ch)}",
            "visible_visuals": visible_count,
            "hidden_visuals": hidden_count,
            "margins_px": margins,
            "header_mode": page_header_mode,
            "title_font_size": page_title_size,
            "slicer_count": len(slicers),
            "kpi_count": len(kpi_cards),
            "fractional_positions": fractional,
            "visible_overlaps": overlaps,
            "off_canvas": off_canvas,
        })

    # Fail closed on malformed/unsupported visual geometry or unknown spacing audit status.
    if geometry_errors or spacing_res.get("status") in ("unknown", "blocked"):
        return {
            "schema": SCHEMA,
            "tool": "vqs.xray",
            "verdict": "blocked",
            "status": "blocked",
            "source_sha256": before_digest,
            "geometry_errors": geometry_errors,
            "spacing_status": spacing_res.get("status"),
            "reason": (
                f"unmeasurable or malformed visual geometry ({len(geometry_errors)} error(s), "
                f"spacing_status={spacing_res.get('status')})"
            ),
            "limitations": list(LIMITATIONS),
        }

    # 3. Synthesize cross-page drift (only emit dimensions with ACTUAL inconsistency).
    cross_page_drift: list[dict[str, Any]] = []

    if len(margin_by_page) >= 2:
        for side in ("left", "top", "right", "bottom"):
            vals = {pid: m[side] for pid, m in margin_by_page.items() if side in m}
            if vals and (max(vals.values()) - min(vals.values())) > 2.0:
                cross_page_drift.append({
                    "dimension": f"outer_margin_{side}",
                    "values_by_page": vals,
                })

    active_header_modes = {pid: m for pid, m in header_modes.items() if m != "none"}
    if len(set(active_header_modes.values())) > 1:
        cross_page_drift.append({
            "dimension": "header_textbox_convention",
            "values_by_page": active_header_modes,
        })

    if len(set(title_sizes_by_page.values())) > 1:
        cross_page_drift.append({
            "dimension": "page_title_font_size",
            "values_by_page": title_sizes_by_page,
        })

    if len(slicer_y_by_page) >= 2:
        sy_flat = {pid: sorted(vs) for pid, vs in slicer_y_by_page.items()}
        if len({tuple(v) for v in sy_flat.values()}) > 1:
            cross_page_drift.append({"dimension": "slicer_top_y_px", "values_by_page": sy_flat})
    if len(slicer_h_by_page) >= 2:
        sh_flat = {pid: sorted(vs) for pid, vs in slicer_h_by_page.items()}
        if len({tuple(v) for v in sh_flat.values()}) > 1:
            cross_page_drift.append({"dimension": "slicer_height_px", "values_by_page": sh_flat})

    if len(kpi_y_by_page) >= 2:
        ky_flat = {pid: sorted(vs) for pid, vs in kpi_y_by_page.items()}
        if len({tuple(v) for v in ky_flat.values()}) > 1:
            cross_page_drift.append({"dimension": "kpi_row_top_y_px", "values_by_page": ky_flat})
    if len(kpi_h_by_page) >= 2:
        kh_flat = {pid: sorted(vs) for pid, vs in kpi_h_by_page.items()}
        if len({tuple(v) for v in kh_flat.values()}) > 1:
            cross_page_drift.append({"dimension": "kpi_row_height_px", "values_by_page": kh_flat})
    if len(kpi_bold_by_page) >= 2:
        kb_flat = {pid: sorted(vs) for pid, vs in kpi_bold_by_page.items()}
        if len({tuple(v) for v in kb_flat.values()}) > 1:
            cross_page_drift.append({"dimension": "kpi_label_weight", "values_by_page": kb_flat})

    for role, by_pg in sorted(radii_by_role_page.items()):
        all_r = {r for rs in by_pg.values() for r in rs}
        if len(all_r) > 1:
            cross_page_drift.append({
                "dimension": f"border_radius_{role}_px",
                "values_by_page": {pid: sorted(rs) for pid, rs in by_pg.items()},
            })

    for role, by_pg in sorted(padding_by_role_page.items()):
        all_p = {p for ps in by_pg.values() for p in ps}
        if len(all_p) > 1:
            cross_page_drift.append({
                "dimension": f"container_padding_{role}",
                "values_by_page": {pid: sorted(ps) for pid, ps in by_pg.items()},
            })

    all_gstyles = {g for gs in gridline_by_page.values() for g in gs}
    if len(all_gstyles) > 1:
        cross_page_drift.append({
            "dimension": "chart_gridline_style",
            "values_by_page": {pid: sorted(gs) for pid, gs in gridline_by_page.items()},
        })

    # 4. Synthesize semantic color conflicts & unpinned shared-dimension risks.
    color_conflicts: list[dict[str, Any]] = []
    for (fld, lit_val), occs in sorted(pinned_field_values.items()):
        distinct = sorted({o["color"] for o in occs})
        if len(distinct) > 1:
            color_conflicts.append({
                "kind": "same_value_color_conflict",
                "field": fld,
                "value": lit_val,
                "colors": distinct,
                "occurrences": occs,
            })

    unpinned_risks: list[dict[str, Any]] = []
    for item in unpinned_bound_visuals:
        fld = item["field"]
        if fld in pinned_fields:
            unpinned_risks.append({
                "kind": "unpinned_shared_dimension_color",
                **item,
                "pinned_elsewhere": sorted(pinned_fields[fld]),
                "hint": (
                    f"{item['page_id']}/{item['visual_id']} ({item['visual_type']}) binds {fld} without explicit "
                    "dataPoint colors, while another visual pins explicit colors for the same field. "
                    "Power BI's default alphabetic assignment may invert colors across pages."
                ),
            })

    # 5. Optional baseline diff (fail closed if baseline cannot be read or compared).
    baseline_diff: dict[str, Any] | None = None
    if baseline is not None:
        try:
            base_report_str, _ = resolve_project_input(baseline, None)
            baseline_diff = _diff_against_baseline(report_path, read_data, Path(base_report_str))
        except ValueError as exc:
            baseline_diff = {"error": str(exc)}
        if not isinstance(baseline_diff, Mapping) or "error" in baseline_diff:
            err_msg = baseline_diff.get("error", "baseline comparison failed") if isinstance(baseline_diff, Mapping) else "baseline comparison failed"
            return {
                "schema": SCHEMA,
                "tool": "vqs.xray",
                "verdict": "blocked",
                "status": "blocked",
                "source_sha256": before_digest,
                "baseline_diff": baseline_diff,
                "reason": f"baseline comparison failed: {err_msg}",
                "limitations": list(LIMITATIONS),
            }
        # Re-verify report + referenced model digest after baseline comparison to catch mid-run edits.
        if source_digest(report_path) != before_digest:
            return {
                "schema": SCHEMA,
                "tool": "vqs.xray",
                "verdict": "blocked",
                "status": "blocked",
                "source_sha256": before_digest,
                "reason": "report or referenced model changed during baseline comparison",
                "limitations": list(LIMITATIONS),
            }

    # 6. Summary counts for quick agent triage.
    total_overlaps = sum(len(p["visible_overlaps"]) for p in page_summaries)
    total_fractional = sum(len(p["fractional_positions"]) for p in page_summaries)
    total_off_canvas = sum(len(p["off_canvas"]) for p in page_summaries)
    total_color_issues = len(color_conflicts) + len(unpinned_risks) + len(multi_color_bars)
    spacing_findings = spacing_res.get("findings") or []

    status = (
        "fail"
        if (total_overlaps > 0 or total_off_canvas > 0 or spacing_res.get("status") == "fail")
        else "attention"
        if (
            total_fractional > 0
            or cross_page_drift
            or total_color_issues > 0
            or table_alerts
            or spacing_findings
            or kpi_fill_outliers
            or truncated_bars
        )
        else "no_static_alerts"
    )
    verdict = (
        "fail" if status == "fail"
        else "review_required" if status == "attention"
        else "no_static_alerts"
    )

    result = {
        "schema": SCHEMA,
        "tool": "vqs.xray",
        "verdict": verdict,
        "status": status,
        "source_sha256": before_digest,
        "summary": {
            "page_count": len(page_summaries),
            "visible_visuals": sum(p["visible_visuals"] for p in page_summaries),
            "hidden_visuals": sum(p["hidden_visuals"] for p in page_summaries),
            "visible_overlaps": total_overlaps,
            "off_canvas_visuals": total_off_canvas,
            "fractional_positions": total_fractional,
            "cross_page_drift_count": len(cross_page_drift),
            "color_findings": total_color_issues,
            "table_utilization_alerts": len(table_alerts),
            "spacing_findings": len(spacing_findings),
            "design_findings": len(kpi_fill_outliers) + len(truncated_bars),
        },
        "pages": page_summaries,
        "cross_page_drift": cross_page_drift,
        "color_audit": {
            "theme_data_colors": theme_colors,
            "same_value_conflicts": color_conflicts,
            "unpinned_shared_dimensions": unpinned_risks,
            "multi_color_bars": multi_color_bars,
        },
        "table_utilization": table_alerts,
        "design_audit": {
            "kpi_fill_outliers": kpi_fill_outliers,
            "truncated_bar_axes": truncated_bars,
        },
        "spacing_audit": {
            "status": spacing_res.get("status"),
            "finding_count": len(spacing_findings),
            "findings": spacing_findings,
            "fidelity_coverage": spacing_res.get("fidelity_coverage"),
        },
        "baseline_diff": baseline_diff,
        "source_issues": issues,
        "limitations": list(LIMITATIONS),
    }
    result["findings"] = flat_findings(result, visuals_docs)
    if style_rows:
        result["style_by_visual"] = style_by_visual
    return result


def _mode_value(values: list[Any]) -> Any:
    keys = [json.dumps(v, sort_keys=True) for v in values]
    best = max(sorted(set(keys)), key=keys.count)
    return json.loads(best)


def flat_findings(payload: Mapping[str, Any], visuals_docs: Mapping[tuple[str, str], Any]) -> list[dict[str, Any]]:
    """Every xray observation as one record with a stable id, severity and, where exact, a fix.

    ``severity`` is ``review`` (a measured inconsistency or risk; gated when new) or
    ``advisory`` (a style nudge; never gated). ``fix`` lists JSON-pointer ``replace``
    ops on report-relative files; agents apply them to their own working copy.
    """
    out: dict[str, dict[str, Any]] = {}

    def add(rule: str, page: str | None, visual: str | None, message: str, *,
            severity: str = "review", fix: list[dict[str, Any]] | None = None,
            extra: str = "", magnitude: list[int] | None = None) -> None:
        ident = f"xray.{rule}" + (f"|page={page}" if page else "") + (
            f"|visual={visual}" if visual else "") + extra
        record = {"id": ident, "rule": rule, "severity": severity,
                  "page": page, "visual": visual, "message": message, "fix": fix}
        if magnitude is not None:
            record["magnitude"] = magnitude
        out.setdefault(ident, record)

    for page in payload.get("pages") or []:
        pid = page["page_id"]
        for ov in page.get("visible_overlaps") or []:
            add("overlap", pid, None, f"Visible visuals overlap: {ov}")
        for oc in page.get("off_canvas") or []:
            add("off_canvas", pid, oc["visual_id"], f"Visual extends past the canvas: {oc['bounds']}")
        for fr in page.get("fractional_positions") or []:
            vid = fr["visual_id"]
            doc = visuals_docs.get((pid, vid))
            ops = [{"file": f"definition/pages/{pid}/visuals/{vid}/visual.json", "op": "replace",
                    "pointer": f"/position/{key}", "from": _at(doc, f"/position/{key}"),
                    "to": round(float(value))}
                   for key, value in fr["coords"].items()
                   if isinstance(_at(doc, f"/position/{key}"), (int, float))]
            add("fractional_position", pid, vid, f"Fractional position {fr['coords']}", fix=ops or None)
    # One finding per style dimension: which pages are "odd" flips with the majority,
    # so a per-page identity would blame pages an edit never touched.
    for drift in payload.get("cross_page_drift") or []:
        values = drift["values_by_page"]
        usual = _mode_value(list(values.values()))
        # A page using only some of the usual values is not odd: removing one table must not raise a finding.
        off = sorted(pid for pid, value in values.items() if value != usual
                     and not (isinstance(value, list) and isinstance(usual, list) and all(v in usual for v in value)))
        if not off:
            continue
        odd = ", ".join(f"{pid}={values[pid]}" for pid in off)
        distinct = len({json.dumps(v, sort_keys=True) for v in values.values()})
        add(f"drift.{drift['dimension']}", None, None,
            f"{drift['dimension']} differs across pages: most use {usual}; {odd}",
            magnitude=[distinct, len(off)])
    color = payload.get("color_audit") or {}
    for conflict in color.get("same_value_conflicts") or []:
        add("color_conflict", None, None,
            f"{conflict['field']}={conflict['value']} uses different colors: {', '.join(conflict['colors'])}",
            extra=f"|field={conflict['field']}|value={conflict['value']}")
    for item in color.get("unpinned_shared_dimensions") or []:
        add("unpinned_shared_color", item["page_id"], item["visual_id"], item["hint"])
    for item in color.get("multi_color_bars") or []:
        add("multi_color_bars", item["page_id"], item["visual_id"],
            item["hint"])
    for item in payload.get("table_utilization") or []:
        doc = visuals_docs.get((item["page_id"], item["visual_id"]))
        add("table_fit_to_content", item["page_id"], item["visual_id"], item["hint"],
            fix=_literal_fix(doc, item["page_id"], item["visual_id"], _TABLE_ADJUST, "'growToFit'"))
    design = payload.get("design_audit") or {}
    outliers = design.get("kpi_fill_outliers") or []
    for item in outliers:
        # The same card slot tinted the same way on several pages is a deliberate highlight.
        repeated = sum((o.get("slot"), o["fill"]) == (item.get("slot"), item["fill"]) for o in outliers) >= 2
        add("kpi_fill_outlier", item["page_id"], item["visual_id"],
            item["hint"] + (" Repeated on other pages, so likely a deliberate highlight." if repeated else ""),
            severity="advisory" if repeated else "review", fix=item.get("fix"))
    for item in design.get("truncated_bar_axes") or []:
        doc = visuals_docs.get((item["page_id"], item["visual_id"]))
        old = _at(doc, _AXIS_START)
        add("truncated_bar_axis", item["page_id"], item["visual_id"], item["hint"],
            fix=_literal_fix(doc, item["page_id"], item["visual_id"], _AXIS_START,
                             _number_literal(0, old)) if isinstance(old, str) else None)
    for f in (payload.get("spacing_audit") or {}).get("findings") or []:
        pid, vid = f.get("page_id"), f.get("visual_id")
        related = f.get("related_visuals") or []
        fix = None
        prop = _LABEL_PROPS.get(f.get("subtype"))
        measured = f.get("measured_discrepancy") or {}
        if prop and vid and _finite(measured.get("peer_mode")):
            doc = visuals_docs.get((pid, vid))
            pointer = f"/visual/objects/labels/0/properties/{prop}/expr/Literal/Value"
            old = _at(doc, pointer)
            if isinstance(old, str):
                fix = _literal_fix(doc, pid, vid, pointer, _number_literal(float(measured["peer_mode"]), old))
        # Display units follow each value's magnitude ($16M total vs $40 per shipment), which static source cannot see.
        add(str(f.get("subtype")), pid, vid, str(f.get("detail")), fix=fix,
            extra="".join(f"|with={r}" for r in related),
            severity="advisory" if f.get("subtype") == "inconsistent_display_units" else "review")
    return sorted(out.values(), key=lambda item: item["id"])


def format_xray_markdown(payload: Mapping[str, Any]) -> str:
    """Render a compact, token-efficient Markdown X-ray report for agents and humans."""
    if payload.get("status") == "blocked":
        lines = [
            "# VQS X-Ray: BLOCKED",
            "",
            f"- **Reason:** {payload.get('reason', 'unreadable report')}",
            f"- **Source issues:** {len(payload.get('source_issues') or [])}",
        ]
        g_errs = payload.get("geometry_errors") or []
        if g_errs:
            lines.append(f"- **Geometry errors ({len(g_errs)}):** {g_errs[:5]}")
        bdiff = payload.get("baseline_diff")
        if isinstance(bdiff, Mapping) and bdiff.get("error"):
            lines.append(f"- **Baseline error:** {bdiff['error']}")
        return "\n".join(lines) + "\n"

    s = payload["summary"]
    status_label = str(payload["status"]).replace("_", " ").upper()
    lines: list[str] = [
        f"# VQS X-Ray ({status_label})",
        "",
        (
            f"**Source SHA-256:** `{str(payload.get('source_sha256', ''))[:16]}` | "
            f"**Pages:** {s['page_count']} | **Visuals:** {s['visible_visuals']} visible, {s['hidden_visuals']} hidden"
        ),
        (
            f"**Hard issues:** {s['visible_overlaps']} overlaps, {s['off_canvas_visuals']} off-canvas, "
            f"{s['fractional_positions']} fractional coords | "
            f"**Consistency:** {s['cross_page_drift_count']} cross-page drifts, {s['color_findings']} color findings, "
            f"{s['table_utilization_alerts']} table width alerts, {s['spacing_findings']} spacing findings, "
            f"{s.get('design_findings', 0)} design findings"
        ),
        "",
        "## Pages",
        "| Page | Canvas | Visuals | Margins L/T/R/B | Header | KPIs | Issues |",
        "| --- | --- | ---: | --- | --- | ---: | --- |",
    ]

    for p in payload.get("pages") or []:
        m = p.get("margins_px") or {}
        m_str = f"{m.get('left', '-')}/{m.get('top', '-')}/{m.get('right', '-')}/{m.get('bottom', '-')}" if m else "-"
        p_issues: list[str] = []
        if p.get("visible_overlaps"):
            p_issues.append(f"{len(p['visible_overlaps'])} overlap")
        if p.get("off_canvas"):
            p_issues.append(f"{len(p['off_canvas'])} off-canvas")
        if p.get("fractional_positions"):
            p_issues.append(f"{len(p['fractional_positions'])} fractional")
        lines.append(
            f"| `{p['page_id']}` ({p['display_name']}) | {p['canvas']} | {p['visible_visuals']} | "
            f"{m_str} | {p['header_mode']} ({p.get('title_font_size') or '-'}) | {p['kpi_count']} | "
            f"{', '.join(p_issues) or 'none'} |",
        )

    bdiff = payload.get("baseline_diff")
    if isinstance(bdiff, Mapping) and "recommended_recapture_pages" in bdiff:
        recap = bdiff["recommended_recapture_pages"]
        unch = bdiff["unchanged_pages"]
        model_label = (
            "not compared (no local model)"
            if bdiff.get("model_scope") == "no_local_model"
            else str(bdiff.get("model_changed", False))
        )
        lines.extend([
            "",
            "## Baseline Diff (Targeted Recapture)",
            f"- **Semantic model changed:** `{model_label}`",
            f"- **Global/theme/model changed:** `{bdiff['global_changed']}`",
            f"- **Recapture needed ({len(recap)}):** {', '.join(f'`{p}`' for p in recap) or 'none'}",
            f"- **Unchanged ({len(unch)}):** {', '.join(f'`{p}`' for p in unch) or 'none'}",
        ])

    drifts = payload.get("cross_page_drift") or []
    if drifts:
        lines.extend(["", "## Cross-Page Style Drift"])
        for d in drifts:
            vals = ", ".join(f"{k}={v}" for k, v in d["values_by_page"].items())
            lines.append(f"- **{d['dimension']}:** {vals}")

    ca = payload.get("color_audit") or {}
    c_con = ca.get("same_value_conflicts") or []
    c_unp = ca.get("unpinned_shared_dimensions") or []
    c_rb = ca.get("multi_color_bars") or []
    if c_con or c_unp or c_rb:
        lines.extend(["", "## Semantic Color & Palette Observations"])
        for c in c_con:
            lines.append(f"- **Color conflict** `{c['field']}={c['value']}`: {', '.join(c['colors'])}")
        for u in c_unp:
            lines.append(
                f"- **Unpinned shared dimension** `{u['page_id']}/{u['visual_id']}` ({u['visual_type']}, "
                f"title={u.get('title')!r}) binds `{u['field']}` with default colors while pinned on {', '.join(u['pinned_elsewhere'])}",
            )
        for r in c_rb:
            lines.append(
                f"- **Multi-color bar chart** `{r['page_id']}/{r['visual_id']}` (title={r.get('title')!r}, "
                f"field=`{r.get('field')}`): {r['hint']}",
            )

    t_alerts = payload.get("table_utilization") or []
    if t_alerts:
        lines.extend(["", "## Table & Matrix Column Utilization"])
        for t in t_alerts:
            lines.append(
                f"- `{t['page_id']}/{t['visual_id']}` (title={t.get('title')!r}): "
                f"{t['width_px']}px wide, {t['projected_columns']} cols, `columnAdjustment='fitToContent'` -> consider `'growToFit'`",
            )

    design = payload.get("design_audit") or {}
    d_rows = [*(design.get("kpi_fill_outliers") or []), *(design.get("truncated_bar_axes") or [])]
    if d_rows:
        lines.extend(["", "## Design Signals"])
        for d in d_rows:
            lines.append(f"- `{d['page_id']}/{d['visual_id']}`: {d['hint']}")

    sp_findings = (payload.get("spacing_audit") or {}).get("findings") or []
    if sp_findings:
        lines.extend(["", f"## Structural Spacing & Fidelity Findings ({len(sp_findings)})"])
        for f in sp_findings[:20]:
            lines.append(f"- `[{f['page_id']}]` **{f['subtype']}** (`{f.get('visual_id')}`): {f['detail']}")
        if len(sp_findings) > 20:
            lines.append(f"- ... ({len(sp_findings) - 20} more in `--format json`)")

    # Show exact fractional coordinate offenders concisely
    frac_rows = [
        (p["page_id"], fr) for p in (payload.get("pages") or []) for fr in (p.get("fractional_positions") or [])
    ]
    if frac_rows:
        lines.extend(["", "## Fractional Coordinates"])
        for pid, fr in frac_rows[:15]:
            lines.append(f"- `{pid}/{fr['visual_id']}` ({fr.get('title') or 'untitled'}): {fr['coords']}")

    fixable = [f for f in payload.get("findings") or [] if f.get("fix")]
    if fixable:
        lines.extend(["", f"## Exact Fixes ({len(fixable)} of {len(payload.get('findings') or [])} findings)",
                      "`vqs set COPY --apply RULE` makes these on a working copy, with proof and undo."])
        for f in fixable[:25]:
            ops = "; ".join(f"`{o['pointer']}` {o['from']!r} -> {o['to']!r}" for o in f["fix"])
            lines.append(f"- `{f['id']}`: `{f['fix'][0]['file']}` {ops}")
        if len(fixable) > 25:
            lines.append(f"- ... ({len(fixable) - 25} more in `--format json`)")

    lines.extend(["", "## Next",
                  "- Compact view for agents (every visual, current formatting, AUTO fixes): `vqs xray REPORT --brief`",
                  "- Fix on a working copy: `vqs set COPY --apply all --dry-run`, then without `--dry-run` (proof + undo)",
                  "- After any edit: `vqs gate EDITED_REPORT --baseline ORIGINAL_REPORT`",
                  "", "## Static Limitations"])
    for lim in payload.get("limitations") or LIMITATIONS:
        lines.append(f"- {lim}")

    return "\n".join(lines) + "\n"


def main_xray(
    report: str | Path,
    *,
    baseline: str | Path | None = None,
    fmt: str = "markdown",
) -> tuple[dict[str, Any], str, int]:
    """CLI/MCP helper returning (payload, formatted_text, exit_code)."""
    payload = xray_report(report, baseline=baseline)
    text = (
        json.dumps(payload, indent=2, ensure_ascii=False)
        if fmt == "json"
        else format_xray_markdown(payload)
    )
    status = payload.get("status")
    rc = 2 if status == "blocked" else 1 if status == "fail" else 0
    return payload, text, rc
