"""Deterministic evidence-only routing signals, never visual quality verdicts."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

RISK_VERSION = "vqs.visual-risk/1"
SUSPECT_ROUTING_VERSION = "vqs.suspect-routing/1"
CARD = frozenset({"card", "multirowcard", "kpi", "newcard", "cardvisual"})
TABLE = frozenset({"pivottable", "table", "tableex", "matrix"})
MAP = frozenset({"map", "filledmap", "azuremap", "arcgismap", "shapeMap".casefold()})
SLICER = frozenset({"slicer"})
AXES = ("barchart", "columnchart", "linechart", "areachart",
        "waterfallchart", "scatterchart", "combochart")

_SEVERITY_RANK = {"fail": 0, "blocked": 1, "review": 2, "pass": 3}


def route_signals(graph: dict[str, Any]) -> dict[str, Any]:
    """Produce inspection priorities solely from proven visual types/geometry.

    Neither a visual type nor a bounding-box intersection is a visual FAIL.
    This stage cannot claim effective typography, visible scrolling or
    clipping; it only chooses which pixels a specialist should inspect.
    """
    page = graph["page_id"]
    signals = []
    for n in graph["nodes"]:
        vid = n["visual_id"]
        typ = n.get("visual_type")
        kind = typ.casefold() if isinstance(typ, str) else ""
        dispatch = []
        reasons = []
        if kind in CARD:
            dispatch.append("kpi_clipping")
            reasons.append("PBIR identifies a KPI/card family visual")
        if kind in TABLE:
            dispatch.append("table_matrix_overflow")
            reasons.append("PBIR identifies a table or matrix")
        if kind in MAP:
            dispatch.append("map_geo_labels")
            reasons.append("PBIR identifies a map visual")
        if kind in SLICER:
            dispatch.append("slicer_filter")
            reasons.append("PBIR identifies a slicer")
        if any(t in kind for t in AXES):
            dispatch.append("cartesian_legend_axes")
            reasons.append("PBIR identifies an axis-oriented chart")
        if kind in ("decompositiontreevisual", "decompositiontree"):
            dispatch.append("decomposition_tree")
            reasons.append("PBIR identifies a decomposition tree")
        if not dispatch:
            dispatch.append("page_scan")
            reasons.append("covered by whole-page scan; subtype-specific review unavailable")
        for specialist in dispatch:
            signals.append({
                "risk_id": f"route:{page}:{vid}:{specialist}",
                "page_id": page,
                "visual_id": vid,
                "visual_type": typ,
                "specialist": specialist,
                "evidence": reasons,
                "unknowns": ["actual rendered defect", "effective theme formatting"],
                "state": "inspection_candidate_not_finding",
            })
    for e in graph["edges"]:
        if e["relation"] == "bounding_boxes_intersect":
            signals.append({
                "risk_id": f"geometry:{page}:{e['from_visual_id']}:{e['to_visual_id']}",
                "page_id": page,
                "visual_id": e["from_visual_id"],
                "related_visual_id": e["to_visual_id"],
                "specialist": "geometry_collision",
                "evidence": ["PBIR visual bounding rectangles have positive intersection"],
                "intersection_pbir": e["intersection_pbir"],
                "unknowns": ["visibility", "transparency", "intentional layering",
                             "actual rendered occlusion"],
                "state": "suspect_requires_pixels",
            })
    return {"schema": RISK_VERSION, "page_id": page, "signals": signals}


def route_suspects(
    *,
    spacing_audit: Mapping[str, Any] | None = None,
    pixel_audit: Mapping[str, Any] | None = None,
    intersection_audit: Mapping[str, Any] | None = None,
    state_diff: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Turn deterministic G0/pixel/intersection/state signals into targeted specialist tasks.

    Clean visuals generate zero specialist tasks, focusing vision review budget
    strictly on measured suspects.
    """
    tasks_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}

    def _add(
        page_id: str | None,
        visual_id: str | None,
        specialist: str,
        severity: str,
        trigger: str,
    ) -> None:
        if not isinstance(page_id, str) or not page_id or not isinstance(visual_id, str) or not visual_id:
            return
        key = (page_id, visual_id, specialist)
        rank = _SEVERITY_RANK.get(severity, 2)
        existing = tasks_by_key.get(key)
        if existing is None:
            tasks_by_key[key] = {
                "page_id": page_id,
                "visual_id": visual_id,
                "specialist": specialist,
                "priority_severity": severity,
                "_rank": rank,
                "triggers": [trigger],
            }
        else:
            if trigger not in existing["triggers"]:
                existing["triggers"].append(trigger)
            if rank < existing["_rank"]:
                existing["_rank"] = rank
                existing["priority_severity"] = severity

    # 1. Spacing / padding / source-fidelity suspects.
    if isinstance(spacing_audit, Mapping):
        for finding in spacing_audit.get("findings", []) or []:
            if not isinstance(finding, Mapping):
                continue
            pid = finding.get("page_id")
            vid = finding.get("visual_id")
            subtype = str(finding.get("subtype") or "")
            sev = str(finding.get("severity") or "review")
            if subtype in ("zero_framed_padding", "peer_padding_inconsistency", "declared_padding_below_minimum"):
                _add(pid, vid, "padding_asymmetry", sev, f"spacing:{subtype}")
            elif subtype == "axis_range_clips_data":
                _add(pid, vid, "chart_plot_occupancy", sev, f"spacing:{subtype}")

    # 2. Pixel QA v2 suspects.
    if isinstance(pixel_audit, Mapping):
        for region in pixel_audit.get("regions", []) or []:
            if not isinstance(region, Mapping):
                continue
            pid = region.get("page_id")
            vid = region.get("visual_id")
            kind = str(region.get("visual_type") or "").casefold()
            for finding in region.get("findings", []) or []:
                if not isinstance(finding, Mapping):
                    continue
                fkind = str(finding.get("kind") or "")
                sev = str(finding.get("severity") or "review")
                if fkind == "unbalanced_visual_padding_review":
                    _add(pid, vid, "padding_asymmetry", sev, f"pixel:{fkind}")
                elif fkind == "edge_clipping_review":
                    target_spec = "kpi_clipping" if kind in CARD else "text_clipping"
                    _add(pid, vid, target_spec, sev, f"pixel:{fkind}")
                elif fkind == "low_rendered_contrast_review":
                    _add(pid, vid, "legibility_contrast", sev, f"pixel:{fkind}")
                elif fkind in ("broken_or_placeholder_visual_review", "rendered_data_visual_blank", "rendered_map_plot_blank"):
                    _add(pid, vid, "broken_visual_state", sev, f"pixel:{fkind}")
                elif fkind == "sparse_visual_needs_review":
                    target_spec = "kpi_clipping" if kind in CARD else "chart_plot_occupancy"
                    _add(pid, vid, target_spec, sev, f"pixel:{fkind}")
                elif fkind in ("table_scrollbar_detected_review", "table_trailing_dead_space_review"):
                    _add(pid, vid, "table_matrix_overflow", sev, f"pixel:{fkind}")

    # 3. Intersection occlusion suspects (benign decorative layering is skipped!).
    if isinstance(intersection_audit, Mapping):
        for item in intersection_audit.get("intersections", []) or []:
            if not isinstance(item, Mapping):
                continue
            if item.get("classification") == "rendered_occlusion_suspect":
                _add(
                    item.get("page_id"),
                    item.get("to_visual_id") or item.get("from_visual_id"),
                    "occlusion_conflict",
                    str(item.get("severity") or "review"),
                    "intersection:rendered_occlusion_suspect",
                )

    # 4. Slicer/bookmark state regressions.
    if isinstance(state_diff, Mapping):
        for finding in state_diff.get("findings", []) or []:
            if not isinstance(finding, Mapping):
                continue
            pid = finding.get("page_id")
            vid = finding.get("visual_id")
            subtype = str(finding.get("subtype") or "")
            sev = str(finding.get("severity") or "review")
            if "blank" in subtype or "broken" in subtype:
                _add(pid, vid, "broken_visual_state", sev, f"state_diff:{subtype}")
            elif "clipping" in subtype:
                _add(pid, vid, "text_clipping", sev, f"state_diff:{subtype}")
            elif "contrast" in subtype:
                _add(pid, vid, "legibility_contrast", sev, f"state_diff:{subtype}")
            elif "scrollbar" in subtype:
                _add(pid, vid, "table_matrix_overflow", sev, f"state_diff:{subtype}")
            elif subtype == "unexpectedly_frozen_visual":
                _add(pid, vid, "interaction_response", sev, f"state_diff:{subtype}")

    ordered = sorted(
        tasks_by_key.values(),
        key=lambda t: (t["_rank"], t["page_id"], t["visual_id"], t["specialist"]),
    )
    clean_tasks = [
        {
            "page_id": t["page_id"],
            "visual_id": t["visual_id"],
            "specialist": t["specialist"],
            "priority_severity": t["priority_severity"],
            "triggers": sorted(t["triggers"]),
        }
        for t in ordered
    ]
    return {
        "schema": SUSPECT_ROUTING_VERSION,
        "task_count": len(clean_tasks),
        "tasks": clean_tasks,
    }
