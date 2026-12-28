"""Token-lean agent loop: a compact report map, finished fixes and proven batch edits.

Agents compete with a tool when it hands them problems (they re-derive the fix) or
promises (they re-check them). `brief` gives every visual's current formatting in one
read; `set --apply` turns findings into the exact edits; every `set` prints the evidence
an agent would otherwise build by hand (changed files, untouched files, xray before ->
after, Microsoft validation, undo).
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from vqs.pbix import accepts_pbix
from vqs.powerbi.author import mscli

GUIDE = """\
`vqs` checks and edits Power BI reports (PBIR). REPORT = the .pbip, its folder or the *.Report folder; most
commands also take a .pbix. Before the first edit, copy the whole project
folder (report and model): the report in that untouched copy is ORIGINAL.

After EVERY change to a visual, page, filter, title, measure or table, before you say it is done:
   vqs gate REPORT --baseline ORIGINAL --format text : names every problem your change added, e.g. a new chart that
   repeats one number in every bar (add --style-only if only the look may change). For a small edit this is enough.
   vqs check REPORT : after adding a chart, or if numbers look odd: all that readers may misunderstand, old problems too
A valid file can still show wrong or meaningless charts, and Microsoft's validator does not see that. Fix what
gate names (for a switched-off relationship: a measure with USERELATIONSHIP, or switch it on if the task is to
repair the report), say so, and tell the person about old problems that affect your work. Exit code 1 = findings, 2 = not checked.

Faster than reading or editing visual.json by hand:
- What would readers misunderstand? Start with vqs check REPORT --ask (it also names rows the data leaves out and
  switched-off relationships), then read the formulas and data queries (.tmdl files) yourself: no rule sees a wrong calculation, and no findings does not mean no problems.
- Where does a number come from? vqs check REPORT --about "NAME" (a number, a visual's title or a page).
- Every visual (id, type, box, title, fields, formatting) and what is inconsistent: vqs xray REPORT --brief
- Formatting and titles, many per call: vqs set COPY "VISUAL object.property=value" ...
  e.g. "p1_kpi1 labels.labelPrecision=1" "p2_bar title.text=Sales by region" "p3_kpi1 border.radius=8"
  (PAGE/VISUAL if a name repeats; a wrong property name prints the valid ones). It edits in place, so run it on
  a working copy or a committed project. It proves its own work and prints an undo command.
- Make the pages consistent: vqs set COPY --apply all --dry-run, read the edits, then without --dry-run. This makes
  the findings marked AUTO. Apply OPTIONAL ones by name, and only if the task asks: --apply RULE [--pages 01,02]
- New colours, dark mode, brand or the look of another report, all pages at once, as a copy outside the project:
  vqs restyle REPORT --palette NAME|--brand "#0B5FFF"|--style OTHER_REPORT [--mode dark] [--out DIR]
- The same for every report in a folder (new company colours): vqs fleet FOLDER, same options; open those it lists
- See the pages before and after: vqs look COPY --baseline ORIGINAL (Windows with Power BI Desktop)
Values: labelDisplayUnits = unit divisor (1000 thousands, 1000000 millions); labelPrecision = decimals;
columnAdjustment fitToContent|growToFit|fixedWidth; gridlineStyle solid|dashed|dotted; radius/padding px.
"""

# Microsoft catalog property type -> `expr encode --kind`; None = infer from the value.
_KINDS = {"bool": "bool", "integer": "integer", "numeric": "number", "formatting": "number",
          "text": "string", "enum": "string", "enumeration": "string", "fill": "color"}
# Drift dimensions whose majority value is safe to copy, and what xray calls each value.
_DRIFT_EDIT = ("border_radius_", "container_padding_", "kpi_label_weight", "chart_gridline_style")
# Other drift xray measures: geometry or text, left to the agent.
_DRIFT_PROPERTY = {"kpi_row_height_px": "position (move/resize)", "kpi_row_top_y_px": "position (move/resize)",
                   "outer_margin_bottom": "position (move/resize)", "slicer_top_y_px": "position (move/resize)",
                   "slicer_height_px": "position (move/resize)", "page_title_font_size": "header textbox text style"}
# Only when named: fractional_position moves visuals; table width and a single highlighted KPI card are
# design judgements. Advisory findings are never part of --apply all either.
_NOT_IN_ALL = {"fractional_position", "table_fit_to_content", "kpi_fill_outlier"}


def _in_all(fix: dict) -> bool:
    return fix["rule"] not in _NOT_IN_ALL and fix.get("severity") != "advisory"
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


@functools.lru_cache(maxsize=512)  # catalog lookups and encodings are pure; one call each per run
def _cli(*args: str) -> dict:
    out = mscli._run([mscli.TOOL_NAME, *args], 60)
    try:
        return json.loads(out["stdout"])
    except ValueError:
        return {"error": {"message": (out["stderr"] or out["stdout"] or str(out["note"])).strip()[-300:]}}


def _kind(prop_type: str | None, value: str) -> str:
    if prop_type in _KINDS:
        return _KINDS[prop_type]
    if value.lower() in ("true", "false"):
        return "bool"
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        return "color"
    return "number" if re.fullmatch(r"-?\d+(\.\d+)?", value) else "string"


def _typeable(raw: Any) -> str:
    """A PBIR literal as `vqs set` takes it: 8D -> 8, 1L -> 1, 'solid' -> solid."""
    if not isinstance(raw, str):
        return json.dumps(raw)
    if len(raw) > 1 and raw[0] == raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    return raw[:-1] if re.fullmatch(r"-?\d+(\.\d+)?[DLM]", raw) else raw


def _literal(value: Any) -> str | None:
    try:
        if "solid" in value:
            value = value["solid"]["color"]
        return _typeable(value["expr"]["Literal"]["Value"])
    except (KeyError, TypeError):
        return None if value is None else "(expression)"


def _number(value: Any) -> str:
    return f"{float(value):g}"


def _drift_edits(dimension: str, usual: Any, rows: list[dict]) -> list[str]:
    """`VISUAL object.property=value` lines that copy the majority style, or [] if not safe."""
    if not (dimension.startswith(_DRIFT_EDIT) and isinstance(usual, list) and len(usual) == 1):
        return []
    want = usual[0]
    if dimension.startswith("border_radius_"):
        assigns = [("border.radius", _number(want))]
    elif dimension.startswith("container_padding_"):
        sides = str(want).split(",")
        if want == "unset" or len(sides) != 4:
            return []
        assigns = [(f"padding.{side}", value) for side, value in zip(("top", "right", "bottom", "left"), sides)]
    elif dimension == "kpi_label_weight":
        if want not in ("bold", "normal"):
            return []
        assigns = [("labels.bold", "true" if want == "bold" else "false")]
    else:
        if want not in ("solid", "dashed", "dotted"):
            return []  # theme default cannot be written back as a value
        looks = [{k: _literal(v) for k, v in (r.get("look") or {}).items()} for r in rows
                 if r["dimension"] == dimension and r["value"] == want]
        look = max(looks, key=looks.count, default={})
        assigns = [("valueAxis.gridlineStyle", want),
                   *((f"valueAxis.{k}", v) for k, v in look.items() if v and v != "(expression)")]
    return [f"{r['page']}/{r['visual']} {prop}={value}"
            for r in rows if r["dimension"] == dimension and r["value"] != want
            and not (dimension == "chart_gridline_style" and r["value"] == "hidden")  # hidden on purpose
            for prop, value in assigns]


def auto_fixes(payload: dict) -> dict[str, dict]:
    """finding id -> {"rule", "lines": set lines, "ops": JSON-pointer ops} for every finding VQS can fix."""
    from vqs.xray import _mode_value

    rows = payload.get("style_by_visual") or []
    drift = {f"xray.drift.{d['dimension']}": d for d in payload.get("cross_page_drift") or []}
    fixes = {}
    for f in payload.get("findings") or []:
        d = drift.get(f["id"])
        lines = _drift_edits(d["dimension"], _mode_value(list(d["values_by_page"].values())), rows) if d else []
        if lines or f.get("fix"):
            fixes[f["id"]] = {"rule": f["rule"], "page": f.get("page"), "severity": f.get("severity"),
                              "lines": lines, "ops": f.get("fix") or []}
    return fixes


def _select(fixes: dict[str, dict], tokens: list[str]) -> tuple[list[dict], list[str]]:
    chosen, errors = {}, []
    for token in tokens:
        key = token.removeprefix("xray.")
        hits = {i: f for i, f in fixes.items()
                if (key == "all" and _in_all(f)) or i.removeprefix("xray.") == key or f["rule"] == key}
        if not hits and key != "all":
            optional = sorted({f["rule"] for f in fixes.values()})
            errors.append(f"--apply {token}: no such fix; available: "
                          + (", ".join(["all", *optional]) if optional else "none (no finding has an exact fix)"))
        chosen.update(hits)
    return list(chosen.values()), errors


def _resolve(line: str, visuals: list[dict]) -> tuple[tuple | None, str | None]:
    m = _ASSIGN.match(line)
    if not m:
        return None, f"cannot parse {line!r}; use: VISUAL object.property=value (or PAGE/VISUAL ...)"
    sel, obj, prop, value = m["sel"], m["obj"], m["prop"], m["val"].strip("\"'")
    page, _, name = sel.rpartition("/")
    hits = [v for v in visuals if v["name"] == name and (not page or v["page"] == page)]
    if len(hits) != 1:
        where = ", ".join(f"{v['page']}/{v['name']}" for v in hits)
        return None, f"{sel}: {'ambiguous: ' + where if hits else 'no such visual'}"
    target = hits[0]
    info = _cli("formatting", "describe-property", target["type"], obj, prop)
    if "error" in info:
        avail = (info["error"].get("details") or {}).get("availableProperties")
        return None, f"{sel} {obj}.{prop}: {info['error'].get('message')}" + (
            f" Available: {', '.join(avail)}" if avail else "")
    data = info.get("data") or {}
    kind = _kind((data.get("property") or {}).get("type"), value)
    if kind == "string":  # Power BI doubles an apostrophe, Microsoft's encoder does not; its launcher refuses & % $ ;
        encoded = {"data": {"expr": {"Literal": {"Value": "'" + value.replace("'", "''") + "'"}}}}
    else:
        encoded = _cli("expr", "encode", "--kind", kind, value)
    if "data" not in encoded:
        return None, f"{sel} {obj}.{prop}={value}: {(encoded.get('error') or {}).get('message')}"
    section = "visualContainerObjects" if data.get("_source") == "visualContainerObjects" else "objects"
    return (target, section, obj, prop, encoded["data"]), None


def _apply_assign(target: dict, section: str, obj: str, prop: str, encoded: Any) -> str:
    visual = target["doc"].setdefault("visual", {})
    objects = visual.setdefault(section, {}) if isinstance(visual, dict) else None
    entries = objects.setdefault(obj, []) if isinstance(objects, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f"{target['page']}/{target['name']}: visual.{section}.{obj} is not a list")  # noqa: TRY004 - caller reports one blocked-input type
    entry = next((e for e in entries if isinstance(e, dict) and "selector" not in e), None)
    if entry is None:
        entry = {"properties": {}}
        entries.insert(0, entry)
    props = entry.setdefault("properties", {})
    if not isinstance(props, dict):
        raise ValueError(f"{target['page']}/{target['name']}: {obj} properties is not an object")  # noqa: TRY004 - caller reports one blocked-input type
    before = _literal(props.get(prop))
    props[prop] = encoded
    return f"{target['page']}/{target['name']} {obj}.{prop}: {before or 'default'} -> {_literal(encoded)}"


def _apply_op(op: dict, by_path: dict[str, dict]) -> tuple[str | None, str | None]:
    """One xray JSON-pointer replace; refuses if the source changed since xray read it."""
    target = by_path.get(str(op.get("file")))
    parts = [p.replace("~1", "/").replace("~0", "~") for p in str(op.get("pointer", "")).split("/")[1:]]
    if target is None or op.get("op") != "replace" or not parts:
        return None, f"cannot apply fix to {op.get('file')}{op.get('pointer')}"
    node = target["doc"]
    for part in parts[:-1]:
        node = node[int(part)] if isinstance(node, list) and part.isdigit() else (
            node.get(part) if isinstance(node, dict) else None)
        if node is None:
            return None, f"{target['page']}/{target['name']}: {op['pointer']} no longer exists"
    leaf = int(parts[-1]) if isinstance(node, list) and parts[-1].isdigit() else parts[-1]
    if not (isinstance(node, dict) or (isinstance(leaf, int) and leaf < len(node))) or "to" not in op:
        return None, f"{target['page']}/{target['name']}: {op['pointer']} no longer exists"
    current = node[leaf] if isinstance(node, list) else node.get(leaf)
    if current != op.get("from"):
        return None, f"{target['page']}/{target['name']}: {op['pointer']} changed since xray read it"
    node[leaf] = op["to"]
    name = op["pointer"].split("/properties/")[-1].split("/expr")[0].replace("/position/", "position.")
    return f"{target['page']}/{target['name']} {name}: {_typeable(op['from'])} -> {_typeable(op['to'])}", None


def _project_files(report_dir: Path) -> dict[str, str]:
    """sha256 of every report and semantic-model file (local caches excluded)."""
    roots = [report_dir, *report_dir.parent.glob(report_dir.name.removesuffix(".Report") + ".SemanticModel")]
    out = {}
    for root in roots:
        for f in root.rglob("*"):
            if f.is_file() and ".pbi" not in f.relative_to(root).parts[:-1]:
                out[str(f.relative_to(report_dir.parent))] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def _undo_root() -> Path:
    from vqs.cli import _private_run_root

    return _private_run_root() / f"set-{uuid.uuid4().hex[:12]}"


def _review_ids(payload: dict) -> set[str]:
    return {f["id"] for f in payload.get("findings") or [] if f.get("severity") == "review"}


_LISTED = 40  # edits shown one by one; more are grouped, so a 150-page report still gives a short answer


def _edit_lines(edits: list[str]) -> list[str]:
    """Every edit, or for many edits one line per distinct change with a count."""
    if len(edits) <= _LISTED:
        return edits
    groups: dict[str, list[str]] = {}
    for edit in edits:
        where, _, change = edit.partition(" ")
        groups.setdefault(change, []).append(where)
    ordered = sorted(groups.items(), key=lambda g: -len(g[1]))
    lines = [f"{len(where)} x {change} (e.g. {where[0]})" for change, where in ordered[:_LISTED]]
    if len(ordered) > _LISTED:
        lines.append(f"... {len(ordered) - _LISTED} more kinds of change")
    return [*lines, f"{len(edits)} edits in total; one by one: --dry-run --pages PAGE"]


def _on_page(page: str | None, pages: list[str] | None) -> bool:
    return not pages or any(str(page or "").startswith(prefix) for prefix in pages)


def _check_pages(pages: list[str] | None, names: list[str]) -> list[str] | None:
    """The page prefixes, stripped; a blank or unknown one is refused, it would silently mean all or none."""
    if not pages:
        return None
    pages = [p.strip() for p in pages]
    unknown = [p for p in pages if not p or not any(n.startswith(p) for n in names)]
    if unknown:
        raise ValueError(f"no such page: {', '.join(repr(p) for p in unknown)}; pages are: {', '.join(sorted(names))}")
    return pages


def _validation_lines(before: dict, after: dict) -> tuple[list[str], int]:
    """(lines, exit code): only problems the edit added count against it; the same files keep the same messages."""
    def problems(result: dict) -> list[str]:
        return [str(p) for p in [*(result.get("errors") or []), *(result.get("warnings") or [])]]

    # An outage is "not checked", also when it was there before the edit.
    unchecked = mscli.not_checked(before) or mscli.not_checked(after) or mscli.schema_gap(before, after)
    errors, warnings = (after.get(f"{k}Count", len(after.get(f"{k}s") or [])) for k in ("error", "warning"))
    line = f"Microsoft validate: {after.get('status')}, {errors} errors, {warnings} warnings"
    if unchecked:
        return [line, f"  not validated: {unchecked}. This is not a pass."], 2
    rows = mscli.introduced(before, after, same_folder=True)
    # The listed messages are capped; a code without a listed message is named by its row.
    listed = list((Counter(problems(after)) - Counter(problems(before))).elements())
    unfetched = [p for p in listed if p.startswith(mscli.THEME_UNREACHABLE)]  # said once, as a note
    listed = [p for p in listed if p not in unfetched]
    old = errors + warnings - sum(r["new"] for r in rows) - len(unfetched)
    unlisted = [f"new {r['severity']}: {r['new']} x {r['code']}" for r in rows
                if not any(p.startswith(r["code"]) for p in listed)]
    return [line + (f" ({old} were there before the edit)" if old > 0 else ""),
            *(["  " + mscli.SCHEMA_NOTE] if after.get("missingSchemas") else []),
            *(["  " + mscli.THEME_NOTE] if mscli.theme_unchecked(after) else []),
            *(f"  {p}"[:240] for p in [*unlisted, *listed][:10])], int(bool(rows))


def set_properties(report: str | Path, lines: list[str], *, validate: bool = True, apply: list[str] | None = None,
                   pages: list[str] | None = None, dry_run: bool = False) -> tuple[list[str], int]:
    """Apply assignments and auto-fixes all-or-nothing, then prove the result. Returns (lines, exit code)."""
    from vqs.xray import xray_report

    try:
        report_dir = _report_dir(report)
        visuals = _visuals(report_dir)
        pages = _check_pages(pages, _page_folders(report_dir, visuals))
    except ValueError as exc:
        return [f"error: {exc}", "nothing was written"], 2
    before = xray_report(report_dir, style_rows=True)
    if before.get("status") == "blocked":
        return [f"error: xray blocked: {before.get('reason')}", "nothing was written"], 2
    errors, ops = [], []
    lines = list(lines)
    if apply:
        chosen, errors = _select(auto_fixes(before), apply)
        lines += [ln for f in chosen for ln in f["lines"] if _on_page(ln.split("/", 1)[0], pages)]
        ops = [op for f in chosen if _on_page(f["page"], pages) for op in f["ops"]]
    plan = []
    for line in dict.fromkeys(lines):
        item, error = _resolve(line, visuals)
        if error:
            errors.append(error)
        elif not _on_page(item[0]["page"], pages):
            errors.append(f"{line}: {item[0]['page']} is not one of the pages {', '.join(pages)}")
        else:
            plan.append(item)
    seen = {}
    for target, section, obj, prop, encoded in plan:
        if seen.setdefault((target["path"], section, obj, prop), encoded) != encoded:
            errors.append(f"{target['page']}/{target['name']} {obj}.{prop}: set to two different values")
    if errors:
        return [f"error: {e}" for e in errors] + ["nothing was written"], 2
    if not plan and not ops:
        optional = sorted({f["rule"] for f in auto_fixes(before).values() if not _in_all(f)})
        return ["nothing to change: no AUTO fix applies"
                + (f"; OPTIONAL fixes (apply by name if the task asks): {', '.join(optional)}" if optional else "")], 0

    hashes_before = _project_files(report_dir)
    originals = {t["path"]: t["path"].read_bytes() for t in visuals}
    by_path = {str(t["path"].relative_to(report_dir)).replace("\\", "/"): t for t in visuals}
    out, touched = [], {}
    for target, section, obj, prop, encoded in plan:
        try:
            out.append(_apply_assign(target, section, obj, prop, encoded))
        except ValueError as exc:
            return [f"error: {exc}", "nothing was written"], 2
        touched[target["path"]] = target["doc"]
    for op in ops:
        text, error = _apply_op(op, by_path)
        if error:
            return [f"error: {error}", "nothing was written"], 2
        out.append(text)
        touched[by_path[op["file"]]["path"]] = by_path[op["file"]]["doc"]
    if dry_run:
        return [*_edit_lines(out), f"dry run: {len(out)} edits in {len(touched)} files; nothing was written"], 0

    checked_before = mscli.validate(report_dir) if validate else {}
    if validate and (reason := mscli.not_checked(checked_before)):
        return [f"error: not validated: {reason}",
                "nothing was written; see vqs doctor, or vqs set --no-validate to edit without the check"], 2
    out = _edit_lines(out)
    new_bytes = {p: (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
                 for p, doc in touched.items()}
    undo = _undo_root()
    for path in touched:
        rel = path.relative_to(report_dir)
        (undo / rel).parent.mkdir(parents=True, exist_ok=True)
        (undo / rel).write_bytes(originals[path])
    (undo / "undo.json").write_text(json.dumps({  # written first, so a failed write below is still undoable
        "report": str(report_dir.resolve()),
        "files": {str(p.relative_to(report_dir)).replace("\\", "/"): hashlib.sha256(b).hexdigest()
                  for p, b in new_bytes.items()}}, indent=1), encoding="utf-8")
    written = []
    try:
        for path, data in new_bytes.items():
            path.write_bytes(data)
            written.append(path)
    except OSError as exc:  # e.g. a file locked by Desktop: put back what was already written
        for path in written:
            path.write_bytes(originals[path])
        return [f"error: could not write {path.name}: {exc}", "nothing was changed (partial writes restored)"], 2

    hashes_after = _project_files(report_dir)
    changed = sorted(k for k in hashes_after.keys() | hashes_before.keys()
                     if hashes_after.get(k) != hashes_before.get(k))
    expected = {str(p.relative_to(report_dir.parent)) for p in touched}
    out.append(f"changed {len(changed)} files" + (": " + ", ".join(
        Path(c).parent.name if c.endswith("visual.json") else c for c in changed) if len(changed) <= _LISTED else ""))
    unexpected = sorted(set(changed) - expected)
    out.append(f"all other {len(hashes_after) - len(changed)} report/model files byte-identical"
               if not unexpected else f"UNEXPECTED changes: {unexpected}")
    after = xray_report(report_dir)
    fixed, new = _review_ids(before) - _review_ids(after), _review_ids(after) - _review_ids(before)
    out.append(f"xray review findings: {len(_review_ids(before))} -> {len(_review_ids(after))} "
               f"(fixed {len(fixed)}, new {len(new)})")
    out += [f"  new: {i.removeprefix('xray.')}" for i in sorted(new)]
    out.append(f'undo: vqs set "{report}" --undo "{undo}"')
    if not validate:
        return [*out, "not validated (--no-validate)"], 1 if unexpected else 0
    checked, code = _validation_lines(checked_before, mscli.validate(report_dir))
    return out + checked, max(code, int(bool(unexpected)))


def undo(report: str | Path, undo_dir: str | Path) -> tuple[list[str], int]:
    """Restore files saved by one `vqs set`, only if nothing edited them since."""
    try:
        report_dir = _report_dir(report)
    except ValueError as exc:
        return [f"error: {exc}", "nothing was restored"], 2
    undo_dir = Path(undo_dir)
    try:
        record = json.loads((undo_dir / "undo.json").read_text(encoding="utf-8"))
        files = record["files"]
        if not isinstance(files, dict) or not os.path.samefile(record["report"], report_dir):
            return [f"error: {undo_dir} belongs to {record.get('report')}, not {report_dir}"], 2
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [f"error: unreadable undo record or report: {exc}"], 2
    root = report_dir.resolve()
    for rel, digest in files.items():
        dest = (report_dir / rel).resolve()
        if root not in dest.parents or not (undo_dir / rel).is_file():
            return [f"error: undo record lists {rel!r} outside the report"], 2
        if not dest.is_file() or hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
            return [f"error: {rel} changed after that vqs set; nothing restored"], 2
    for rel in files:
        shutil.copyfile(undo_dir / rel, report_dir / rel)
    return [f"restored {len(files)} files"], 0


# The plain notes alone cut agent cost 41% in the round-3 benchmark; they cover edits vqs set has no rule for.
PBIR_NOTES = """Power BI report editing notes (PBIR): each visual is definition/pages/<page>/visuals/<visual>/visual.json.
Formatting lives in visual.objects.<object>[0].properties.<prop> or, for border, padding, title and
background, visual.visualContainerObjects.<object>[0].properties.<prop>. Values are literal expressions:
{"expr":{"Literal":{"Value":"8D"}}} (D number, L integer, 'quoted' text, true/false).
Look up a property: powerbi-report-author formatting describe-property <visualType> <object> <property>.
Encode a value: powerbi-report-author expr encode --kind number|integer|bool|string|color VALUE.
Common: labels.labelDisplayUnits (1000 thousands, 1000000 millions), labels.labelPrecision (decimals),
valueAxis.gridlineStyle solid|dashed|dotted, columnHeaders.columnAdjustment fitToContent|growToFit|fixedWidth.
Validate: powerbi-report-author validate REPORT (0 errors, 0 warnings).
"""


def write_guide(folder: str | Path) -> Path:
    """Put GUIDE in folder/AGENTS.md (agents read it before their first step); idempotent."""
    if not Path(folder).is_dir():
        raise ValueError(f"not a folder: {folder}")
    path = Path(folder) / "AGENTS.md"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if "<!-- vqs:start -->" in text and "<!-- vqs:end -->" not in text.split("<!-- vqs:start -->", 1)[1]:
        raise ValueError(f"{path} has a vqs:start marker without vqs:end; remove that marker first")
    block = f"<!-- vqs:start -->\n## VQS\n{GUIDE}\n{PBIR_NOTES}<!-- vqs:end -->\n"
    text = re.sub(r"<!-- vqs:start -->.*?<!-- vqs:end -->\n?", lambda _: block, text, flags=re.DOTALL) \
        if "<!-- vqs:start -->" in text else (text + ("\n" if text and not text.endswith("\n") else "") + block)
    path.write_text(text, encoding="utf-8")
    return path


SKILL_DIRS = (".claude/skills/vqs", ".agents/skills/vqs")  # Claude Code; Codex and other agents
_SKILL_MARK = "<!-- vqs:skill"


def write_skill(folder: str | Path) -> list[str]:
    """Install the packaged skill for agents working in folder; somebody else's file is never replaced."""
    skill = (Path(__file__).parent / "agent_skill" / "SKILL.md").read_text(encoding="utf-8")
    lines = []
    for name in SKILL_DIRS:
        path = Path(folder) / name / "SKILL.md"
        if path.exists() and _SKILL_MARK not in path.read_text(encoding="utf-8", errors="replace"):
            lines.append(f"kept {path}: not written by vqs")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(skill, encoding="utf-8")
        lines.append(f"wrote {path}")
    return lines


def _title(doc: dict) -> str:
    try:
        return _typeable(doc["visual"]["visualContainerObjects"]["title"][0]["properties"]["text"]["expr"]["Literal"]["Value"])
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


_BRIEF_PAGES = 15  # above this, brief shows one line per page until pages are named


def _page_folders(report_dir: Path, visuals: list[dict]) -> list[str]:
    """Every page, also one without visuals."""
    return sorted({p.parent.name for p in (report_dir / "definition" / "pages").glob("*/page.json")}
                  | {v["page"] for v in visuals})


def brief(report: str | Path, limit: int = 30, pages: list[str] | None = None) -> str:
    return brief_result(report, limit, pages)[0]


@accepts_pbix("report")
def brief_result(report: str | Path, limit: int = 30, pages: list[str] | None = None) -> tuple[str, str]:
    """(text, xray verdict of the whole report). One short read: every visual (id, type, box, title, fields, formatting) and the findings.

    A large report gets one line per page instead; `pages` (folder-name prefixes) then shows their visuals.
    """
    from vqs.restyle import _page_names
    from vqs.xray import xray_report

    report_dir = _report_dir(report)
    visuals = _visuals(report_dir)
    payload = xray_report(str(report), style_rows=True)
    if payload.get("status") == "blocked":
        raise ValueError(f"xray blocked: {payload.get('reason')}")
    findings = payload.get("findings") or []
    fixes = auto_fixes(payload)
    review = [f for f in findings if f.get("severity") == "review"]
    edits = sum(len(f["lines"]) + len(f["ops"]) for f in fixes.values() if _in_all(f))
    names = _page_names(report_dir)
    folders = _page_folders(report_dir, visuals)
    pages = _check_pages(pages, folders)
    count = Counter(v["page"] for v in visuals)
    lines = [(f"{report_dir.name}: {len(folders)} pages; xray {payload.get('verdict')}; "
              f"{len(review)} review + {len(findings) - len(review)} advisory findings; "
              f"{sum(_in_all(f) for f in fixes.values())} AUTO-fixable ({edits} edits): "
              "vqs set REPORT --apply all --dry-run")]
    page, large = None, not pages and len(folders) > _BRIEF_PAGES
    if large:
        found = Counter(f.get("page") for f in findings)
        lines += [f"[{p}] {json.dumps(names.get(p, p), ensure_ascii=False)} {count[p]} visuals, {found[p]} findings"
                  for p in folders]
        lines.append("Large report: vqs xray REPORT --brief --pages PAGE[,PAGE] shows the visuals and findings of "
                     "those pages (name prefixes). vqs set --apply all needs no page list.")
    if pages:
        findings = [f for f in findings if not f.get("page") or _on_page(f["page"], pages)]
    for v in [] if large else visuals:
        if not _on_page(v["page"], pages):
            continue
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
    if not large:
        lines += [f"[{p}] no visuals" for p in folders if not count[p] and _on_page(p, pages)]
    lines.append("Findings ([r]eview/[a]dvisory; AUTO = vqs set --apply RULE makes the edit):")
    for f in findings[:limit]:
        where = "/".join(x for x in (f.get("page"), f.get("visual")) if x)
        message = str(f.get("message", "")).removeprefix(where).strip() if where else str(f.get("message", ""))
        fix = fixes.get(f["id"])
        hint = (f" {'AUTO' if _in_all(fix) else 'OPTIONAL'} {f['rule']}"
                f" ({len(fix['lines']) + len(fix['ops'])} edit(s))" if fix
                else f" ({_DRIFT_PROPERTY[f['rule'].removeprefix('drift.')]})"
                if f["rule"].removeprefix("drift.") in _DRIFT_PROPERTY else "")
        lines.append(f"  [{f.get('severity', '?')[0]}] {where or '-'} {message[:150]}{hint}")
    if len(findings) > limit:
        lines.append(f"  ... {len(findings) - limit} more: vqs xray REPORT --format json")
    lines.append("Values after '|' are current explicit settings as vqs set takes them (absent = theme default); "
                 "padding=top,right,bottom,left. How to edit: vqs set --help.")
    return "\n".join(lines) + "\n", str(payload.get("verdict"))
