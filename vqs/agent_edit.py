"""Token-lean agent loop: a compact report map and batch formatting edits.

Agents spent most of their tokens finding property names, reading visual.json and
writing one-off JSON scripts. `brief` answers "what is there and what is wrong" in one
short read; `set` turns `visual object.property=value` lines into validated PBIR edits
using Microsoft's own formatting catalog and literal encoder.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from vqs.powerbi.author import mscli

# Microsoft catalog property type -> `expr encode --kind`; None = infer from the value.
_KINDS = {"bool": "bool", "integer": "integer", "numeric": "number", "formatting": "number",
          "text": "string", "enum": "string", "enumeration": "string", "fill": "color"}
# Where `vqs set` edits each cross-page drift xray measures (others are geometry/text).
_DRIFT_PROPERTY = {"border_radius_card_px": "border.radius", "border_radius_chart_px": "border.radius",
                   "container_padding_chart": "padding.top/right/bottom/left",
                   "container_padding_table": "padding.top/right/bottom/left",
                   "chart_gridline_style": "valueAxis.gridlineStyle", "kpi_label_weight": "labels.bold",
                   "kpi_row_height_px": "position (move/resize)", "kpi_row_top_y_px": "position (move/resize)",
                   "outer_margin_bottom": "position (move/resize)"}
_ASSIGN = re.compile(r"^\s*(?P<sel>[^\s=]+)\s+(?P<obj>\w+)\.(?P<prop>\w+)\s*=\s*(?P<val>.*?)\s*$")


def _report_dir(report: str | Path) -> Path:
    from vqs.source_paths import resolve_project_input

    path, _ = resolve_project_input(str(report))
    return Path(path)


def _visuals(report_dir: Path) -> list[dict]:
    rows = []
    for vj in sorted((report_dir / "definition" / "pages").glob("*/visuals/*/visual.json")):
        try:
            doc = json.loads(vj.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"unreadable {vj.relative_to(report_dir)}: {exc}") from exc
        if not isinstance(doc, dict):
            raise ValueError(f"unreadable {vj.relative_to(report_dir)}: top level is not an object")  # noqa: TRY004 - one blocked-input error type for callers
        visual = doc.get("visual") if isinstance(doc.get("visual"), dict) else {}
        rows.append({"page": vj.parents[2].name, "name": doc.get("name") or vj.parent.name,
                     "type": visual.get("visualType") or ("group" if "visualGroup" in doc else "?"),
                     "path": vj, "doc": doc})
    return rows


def _cli(*args: str) -> dict:
    out = mscli._run([mscli.TOOL_NAME, *args], 60)
    try:
        return json.loads(out["stdout"] or "{}")
    except ValueError:
        return {"error": {"message": (out["stderr"] or out["stdout"] or str(out["note"]))[-300:]}}


def _kind(prop_type: str | None, value: str) -> str:
    if prop_type in _KINDS:
        return _KINDS[prop_type]
    if value.lower() in ("true", "false"):
        return "bool"
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        return "color"
    return "number" if re.fullmatch(r"-?\d+(\.\d+)?", value) else "string"


def _literal(value: Any) -> str | None:
    """Current value as `vqs set` takes it (8D -> 8, 1L -> 1, 'solid' -> solid)."""
    try:
        if "solid" in value:
            value = value["solid"]["color"]
        raw = value["expr"]["Literal"]["Value"]
    except (KeyError, TypeError):
        return None if value is None else "(expression)"
    if not isinstance(raw, str):
        return str(raw)
    if len(raw) > 1 and raw[0] == raw[-1] == "'":
        return raw[1:-1]
    return raw[:-1] if re.fullmatch(r"-?\d+(\.\d+)?[DLM]", raw) else raw


def set_properties(report: str | Path, lines: list[str], *, validate: bool = True) -> tuple[list[str], int]:
    """Apply all assignments or none; validate once. Returns (output lines, exit code)."""
    report_dir = _report_dir(report)
    try:
        visuals = _visuals(report_dir)
    except ValueError as exc:
        return [f"error: {exc}", "nothing was written"], 2
    errors, plan = [], []
    for line in lines:
        m = _ASSIGN.match(line)
        if not m:
            errors.append(f"cannot parse {line!r}; use: VISUAL object.property=value (or PAGE/VISUAL ...)")
            continue
        sel, obj, prop, value = m["sel"], m["obj"], m["prop"], m["val"].strip("\"'")
        page, _, name = sel.rpartition("/")
        hits = [v for v in visuals if v["name"] == name and (not page or v["page"] == page)]
        if len(hits) != 1:
            where = ", ".join(f"{v['page']}/{v['name']}" for v in hits)
            errors.append(f"{sel}: {'ambiguous: ' + where if hits else 'no such visual'}")
            continue
        target = hits[0]
        info = _cli("formatting", "describe-property", target["type"], obj, prop)
        if "error" in info:
            avail = (info["error"].get("details") or {}).get("availableProperties")
            errors.append(f"{sel} {obj}.{prop}: {info['error'].get('message')}"
                          + (f" Available: {', '.join(avail)}" if avail else ""))
            continue
        data = info.get("data") or {}
        kind = _kind((data.get("property") or {}).get("type"), value)
        encoded = _cli("expr", "encode", "--kind", kind, value)
        if "data" not in encoded:
            errors.append(f"{sel} {obj}.{prop}={value}: {(encoded.get('error') or {}).get('message')}")
            continue
        section = "visualContainerObjects" if data.get("_source") == "visualContainerObjects" else "objects"
        plan.append((target, section, obj, prop, encoded["data"]))
    if errors:
        return [f"error: {e}" for e in errors] + ["nothing was written"], 2

    out, touched = [], {}
    for target, section, obj, prop, encoded in plan:
        visual = target["doc"].setdefault("visual", {})
        entries = visual.setdefault(section, {}).setdefault(obj, [])
        entry = next((e for e in entries if isinstance(e, dict) and "selector" not in e), None)
        if entry is None:
            entry = {"properties": {}}
            entries.insert(0, entry)
        props = entry.setdefault("properties", {})
        before = _literal(props.get(prop))
        props[prop] = encoded
        touched[target["path"]] = target["doc"]
        out.append(f"{target['page']}/{target['name']} {obj}.{prop}: {before or 'default'} -> {_literal(encoded)}")
    for path, doc in touched.items():
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if not validate:
        return [*out, "not validated (--no-validate)"], 0
    result = mscli.validate(report_dir)
    problems = [*(result.get("errors") or []), *(result.get("warnings") or [])]
    out.append(f"validate: {result.get('status')}, {len(result.get('errors') or [])} errors, "
               f"{len(result.get('warnings') or [])} warnings")
    out += [f"  {p}"[:240] for p in problems[:10]]
    return out, 0 if result.get("status") == "valid" and not problems else 1


def _title(doc: dict) -> str:
    try:
        return doc["visual"]["visualContainerObjects"]["title"][0]["properties"]["text"]["expr"]["Literal"]["Value"].strip("'")
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""


def _fields(doc: dict) -> list[str]:
    state = ((doc.get("visual") or {}).get("query") or {}).get("queryState") or {}
    return [p.get("nativeQueryRef") or p.get("queryRef", "?")
            for role in state.values() if isinstance(role, dict)
            for p in role.get("projections") or [] if isinstance(p, dict)]


# Formatting xray audits, by visual kind, shown so agents need not open visual.json.
_CARD = (("visualContainerObjects", "border", "radius"), ("objects", "labels", "bold"),
         ("objects", "labels", "labelDisplayUnits"), ("objects", "labels", "labelPrecision"))
_CHART = (("visualContainerObjects", "border", "radius"), ("visualContainerObjects", "padding", "*"),
          ("objects", "valueAxis", "gridlineStyle"))
_TABLE = (("visualContainerObjects", "border", "radius"), ("visualContainerObjects", "padding", "*"),
          ("objects", "columnHeaders", "columnAdjustment"))


def _shown(vtype: str) -> tuple:
    from vqs.xray import _COLOR_AUDIT_TYPES, _KPI_CARD_TYPES, _TABLE_TYPES

    low = vtype.lower()
    return _CARD if low in _KPI_CARD_TYPES else _TABLE if low in _TABLE_TYPES \
        else _CHART if low in _COLOR_AUDIT_TYPES else ()


def _current(doc: dict, vtype: str) -> str:
    visual = doc.get("visual") if isinstance(doc.get("visual"), dict) else {}
    values = []
    for section, obj, prop in _shown(vtype):
        entries = (visual.get(section) or {}).get(obj)
        entry = next((e for e in entries if isinstance(e, dict) and "selector" not in e), None) \
            if isinstance(entries, list) else None
        props = (entry or {}).get("properties") or {}
        if prop == "*":  # padding: top,right,bottom,left
            sides = [_literal(props.get(k)) for k in ("top", "right", "bottom", "left")]
            if any(sides):
                values.append(f"{obj}=" + ",".join(x or "-" for x in sides))
            continue
        value = _literal(props.get(prop))
        if value is not None:
            values.append(f"{obj}.{prop}={value}")
    return " ".join(values)


def brief(report: str | Path, limit: int = 30) -> str:
    """One short read: every visual (id, type, title, fields) and the top findings."""
    from vqs.xray import xray_report

    report_dir = _report_dir(report)
    payload = xray_report(str(report))
    findings = payload.get("findings") or []
    review = [f for f in findings if f.get("severity") == "review"]
    lines = [(f"{report_dir.name}: {len({v['page'] for v in _visuals(report_dir)})} pages; "
              f"{len(review)} review + {len(findings) - len(review)} advisory findings")]
    page = None
    for v in _visuals(report_dir):
        if v["page"] != page:
            page = v["page"]
            lines.append(f"[{page}]")
        pos = v["doc"].get("position") or {}
        box = "x{x:.0f} y{y:.0f} w{width:.0f} h{height:.0f}".format(
            **{k: float(pos.get(k) or 0) for k in ("x", "y", "width", "height")})
        title = _title(v["doc"])
        current = _current(v["doc"], v["type"])
        lines.append(f"  {v['name']} {v['type']} {box}" + (f' "{title}"' if title else "")
                     + (f" | {', '.join(_fields(v['doc']))}" if _fields(v["doc"]) else "")
                     + (f" | {current}" if current else ""))
    lines.append("Findings:")
    for f in findings[:limit]:
        fix = "; ".join(f"{o['pointer'].split('/properties/')[-1].split('/expr')[0]}->{o['to']}"
                        for o in f.get("fix") or [])
        where = "/".join(x for x in (f.get("page"), f.get("visual")) if x)
        message = str(f.get("message", "")).removeprefix(where).strip() if where else str(f.get("message", ""))
        prop = _DRIFT_PROPERTY.get(str(f.get("rule", "")).removeprefix("drift."))
        lines.append(f"  [{f.get('severity', '?')[0]}] {where or '-'} {message[:150]}"
                     + (f" FIX {fix}" if fix else "") + (f" (property: {prop})" if prop else ""))
    if len(findings) > limit:
        lines.append(f"  ... {len(findings) - limit} more: vqs xray REPORT --format json")
    lines.append("Values after '|' are current explicit settings, as vqs set takes them (absent = theme default); "
                 "padding=top,right,bottom,left (set padding.top=8 etc.).")
    lines.append("Meanings: labelDisplayUnits = unit divisor (1000 thousands, 1000000 millions); labelPrecision = "
                 "decimals; columnAdjustment fitToContent|growToFit|fixedWidth; gridlineStyle solid|dashed|dotted.")
    lines.append('Edit: vqs set REPORT "VISUAL object.property=value" ... e.g. "p1_kpi1 labels.labelPrecision=1" '
                 '"p3_kpi1 border.radius=8". All-or-nothing: an error writes nothing; prints old -> new per edit, '
                 "then Microsoft validation. No backup or manual check needed. Re-run vqs xray --brief after edits.")
    return "\n".join(lines) + "\n"
