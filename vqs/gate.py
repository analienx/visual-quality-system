"""Pull-request quality gate: fail only on findings a change introduces.

``vqs gate HEAD --baseline BASE`` reviews both report revisions with the
same deterministic static engine and compares them at *finding subject*
granularity (check + page/visual/cohort/pair — the same identity owner
decisions use), so an existing, already-known issue never blocks an
unrelated pull request while every newly introduced problem does.

* New failing or blocked items fail the gate (exit 1). Missing evidence
  introduced by the change (``coverage:*`` blocks) counts as new. A
  coverage issue severe enough to stop measurement (an unreadable visual
  or model document) refuses the comparison instead: the gate is blocked
  (exit 2) and still emits SARIF/annotations naming the reason, because
  an unprovable revision must never read as "nothing new".
* Owner waivers from ``--decisions`` (``vqs.decision-answers/1``) remove
  their subjects from the "new" set; they never touch the baseline.
* ``--emit-baseline`` writes a portable ``vqs.gate-baseline/3`` JSON so CI
  can compare against a stored baseline instead of a second checkout.
* ``--sarif`` writes SARIF 2.1.0 for GitHub code scanning (``baselineState``
  new/unchanged), ``--github`` prints workflow error annotations.

Static source evidence only: a green gate is not native Desktop, G2/G4 or
G6 acceptance.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from vqs import __version__
from vqs.config import SCHEMA_VERSION, policy_sha256
from vqs.pbix import accepts_pbix

BASELINE_SCHEMA = "vqs.gate-baseline/3"
LEGACY_BASELINE_SCHEMA = "vqs.gate-baseline/1"
# /2 predates xray items: every existing consistency finding would read as new.
PRE_XRAY_BASELINE_SCHEMA = "vqs.gate-baseline/2"
GEOMETRY_SEMANTICS = "finite-ieee754-binary64/no-epsilon-v1"
GEOMETRY_UNITS = {"edges": "pbir_canvas_units", "area": "pbir_canvas_units_squared"}
SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
_GATED = ("fail", "blocked")
# Overlap/overflow already come from the measured geometry above.
_XRAY_COVERED_ELSEWHERE = ("overlap", "off_canvas")
_EDGES = ("left", "top", "right", "bottom")
_OVERFLOW = "layout.visuals_within_page"
_OVERLAP = "layout.no_visual_overlap"


def _number(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _finite(value: Any) -> bool:
    return _number(value) and value >= 0


def _geometry(facts: Any) -> dict[str, Any]:
    """Complete, zero-preserving geometry measurements for gate comparison."""
    rules = facts.get("rules") if isinstance(facts, dict) else None
    overlap = rules.get(_OVERLAP) if isinstance(rules, dict) else None
    within = rules.get(_OVERFLOW) if isinstance(rules, dict) else None
    visuals = overlap.get("visuals") if isinstance(overlap, dict) else None
    pages = within.get("pages") if isinstance(within, dict) else None
    if not isinstance(visuals, list) or not isinstance(pages, list):
        return {"status": "blocked", "reason": "complete measured geometry unavailable"}
    rects: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in visuals:
        if not isinstance(raw, dict):
            return {"status": "blocked", "reason": "invalid visual geometry"}
        page, visual = raw.get("page"), raw.get("visual")
        nums = [raw.get(k) for k in ("x", "y", "width", "height")]
        if (not isinstance(page, str) or not page or not isinstance(visual, str)
                or not visual or not all(_number(n) for n in nums)
                or nums[2] < 0 or nums[3] < 0
                or (page, visual) in rects):
            return {"status": "blocked", "reason": "invalid or duplicate visual geometry"}
        z = raw.get("z", 0)
        if not _number(z) or type(raw.get("bound", True)) is not bool:
            return {"status": "blocked", "reason": "invalid visual z order"}
        if not math.isfinite(float(nums[0]) + float(nums[2])) or not math.isfinite(
                float(nums[1]) + float(nums[3])):
            return {"status": "blocked", "reason": "visual edges exceed finite geometry"}
        rects[(page, visual)] = {"x": float(nums[0]), "y": float(nums[1]),
                                 "width": float(nums[2]), "height": float(nums[3]),
                                 "z": float(z), "bound": raw.get("bound", True) is not False}
    canvases: dict[str, tuple[float, float]] = {}
    members = set()
    for raw in pages:
        if not isinstance(raw, dict) or not isinstance(raw.get("visuals"), list):
            return {"status": "blocked", "reason": "invalid page geometry"}
        page, width, height = raw.get("page"), raw.get("width"), raw.get("height")
        if (not isinstance(page, str) or not page or page in canvases
                or not _number(width) or not _number(height)
                or width <= 0 or height <= 0):
            return {"status": "blocked", "reason": "invalid or duplicate page geometry"}
        canvases[page] = (float(width), float(height))
        for member in raw["visuals"]:
            name = member.get("visual") if isinstance(member, dict) else None
            key = (page, name) if isinstance(name, str) else None
            if (key is None or key not in rects or key in members
                    or any(not _number(member.get(axis)) or member[axis] != rects[key][axis]
                           for axis in ("x", "y", "width", "height"))):
                return {"status": "blocked", "reason": "visual bounds disagree with measured geometry"}
            members.add(key)
    if members != set(rects):
        return {"status": "blocked", "reason": "visual geometry lacks page bounds"}
    overflow = []
    for (page, visual), rect in sorted(rects.items()):
        width, height = canvases[page]
        overflow.append({"subject": f"{_OVERFLOW}|page={page}|visual={visual}",
                         "page": page, "visual": visual, "edges": {
                             "left": max(0.0, -rect["x"]),
                             "top": max(0.0, -rect["y"]),
                             "right": max(0.0, rect["x"] + rect["width"] - width),
                             "bottom": max(0.0, rect["y"] + rect["height"] - height)}})
    overlaps = []
    keys = sorted(rects)
    for index, first_key in enumerate(keys):
        for second_key in keys[index + 1:]:
            if first_key[0] != second_key[0]:
                continue
            first, second = rects[first_key], rects[second_key]
            w = max(0.0, min(first["x"] + first["width"], second["x"] + second["width"])
                    - max(first["x"], second["x"]))
            h = max(0.0, min(first["y"] + first["height"], second["y"] + second["height"])
                    - max(first["y"], second["y"]))
            area = w * h if w and h else 0.0
            if not _finite(area) or (area == 0 and w and h):
                return {"status": "blocked", "reason": "overlap is outside measurable binary64 area"}
            behind, front = ((first, second) if first["z"] < second["z"]
                             else (second, first))
            background = (area > 0 and behind["z"] != front["z"]
                          and not behind["bound"]
                          and behind["x"] <= front["x"] and behind["y"] <= front["y"]
                          and behind["x"] + behind["width"] >= front["x"] + front["width"]
                          and behind["y"] + behind["height"] >= front["y"] + front["height"])
            page = first_key[0]
            pair = [first_key[1], second_key[1]]
            overlaps.append({"subject": f"{_OVERLAP}|page={page}|pair={pair[0]}+{pair[1]}",
                             "page": page, "pair": pair, "area": 0.0 if background else area})
    return {"status": "ok", "semantics": GEOMETRY_SEMANTICS, "units": GEOMETRY_UNITS,
            "visual_count": len(overflow), "pair_count": len(overlaps),
            "overflow": overflow, "overlaps": overlaps}


def _policy_identity(config: dict[str, Any]) -> dict[str, str]:
    return {"schema": SCHEMA_VERSION, "sha256": policy_sha256(config)}


def _on_pictures(finding: dict[str, Any]) -> str:
    """In plain words: why contrast could not be judged, and where to look."""
    detail = finding.get("detail") if finding.get("check") == "typography.text_contrast" else None
    detail = detail.get("evidence") if isinstance(detail, dict) else None
    rows = detail.get("unresolved") if isinstance(detail, dict) and not detail.get("failures") else None
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    pages = sorted({str(row.get("page")) for row in rows if row.get("page")})
    return (f"{len(rows)} texts lie on a picture or a see-through area, where VQS cannot judge whether they are readable. "
            f"Look at the page{'s' * (len(pages) > 1)} {', '.join(pages[:8])}{' and more' * (len(pages) > 8)}") if pages else ""


def _items(findings: list[dict[str, Any]], facts: Any) -> list[dict[str, Any]]:
    """Subject-level items for every failing/blocked finding."""
    from vqs.repair.decisions import normalize_findings, subject_of
    from vqs.repair.synthesize import synthesize_plan

    out: dict[str, dict[str, Any]] = {}
    for finding in normalize_findings(findings):
        status, check = finding.get("status"), finding.get("check")
        if status not in _GATED or not isinstance(check, str):
            continue
        result = synthesize_plan([finding], facts)
        found = False
        for record in result["candidates"]:
            subject = subject_of(record)
            out.setdefault(subject, {
                "subject": subject, "check": check, "status": status,
                "page": record.get("page"), "visual": record.get("visual"),
                "message": f"{check}: auto-fixable ({record.get('op')}) - "
                           f"{record.get('rationale', '')}"[:600]})
            found = True
        for record in result["decisions"]:
            # One suggested move can resolve several overlaps; each measured overlap is still its own finding.
            if record.get("status") == "covered_by_candidate" and check != _OVERLAP:
                continue
            subject = record.get("subject") or subject_of(record)
            # Missing comparison evidence cannot inherit a sibling's proved
            # failure status: only proved failures may be owner-waived.
            record_status = "blocked" if record.get("status") == "unsupported" else status
            out.setdefault(subject, {
                "subject": subject, "check": check, "status": record_status,
                "page": record.get("page"), "visual": record.get("visual"),
                "cohort": record.get("cohort"), "pair": record.get("pair"),
                "message": f"{check}: {_on_pictures(finding) or record.get('reason', '')}"[:600]})
            if record_status == "blocked":
                out[subject]["status"] = "blocked"
            found = True
        if not found:
            location = finding.get("location")
            location = location if isinstance(location, dict) else {}
            record = {"check": check, "page": location.get("page"),
                      "visual": location.get("visual")}
            subject = subject_of(record)
            out.setdefault(subject, {
                "subject": subject, "check": check, "status": status,
                "page": record["page"], "visual": record["visual"],
                "message": f"{check}: {status}"})
    return sorted(out.values(), key=lambda item: item["subject"])


def _xray_items(xray: dict[str, Any]) -> list[dict[str, Any]]:
    """xray consistency findings as gate items: a new one is a regression."""
    items = []
    for f in xray.get("findings") or []:
        if f.get("severity") != "review" or f.get("rule") in _XRAY_COVERED_ELSEWHERE:
            continue
        item = {"subject": f["id"], "check": f"xray.{f['rule']}", "status": "fail",
                "page": f.get("page"), "visual": f.get("visual"),
                "message": f"xray.{f['rule']}: {f['message']}"[:600]}
        if "magnitude" in f:
            item["magnitude"] = f["magnitude"]
        items.append(item)
    return items


def _magnitude_ok(value: Any) -> bool:
    return (isinstance(value, list) and len(value) == 2
            and all(type(n) is int and n >= 0 for n in value))


def _drift_worsened(item: dict[str, Any], before: dict[str, Any] | None) -> bool:
    """Cross-page drift that gained a value or an off-majority page is a regression."""
    now, was = item.get("magnitude"), (before or {}).get("magnitude")
    if not (_magnitude_ok(now) and _magnitude_ok(was)):
        return False
    return now[0] > was[0] or now[1] > was[1]


def _online_model(report: str | Path) -> str | None:
    """The online model a report names, as canonical text; None for a local, missing or unreadable reference."""
    from vqs.source_paths import resolve_project_input

    try:
        folder = resolve_project_input(str(report), None)[0]
        doc = json.loads((Path(folder) / "definition.pbir").read_text(encoding="utf-8-sig"))
        link = doc["datasetReference"]["byConnection"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if doc["datasetReference"].get("byPath") or not isinstance(link, dict) or not any(
            isinstance(v, str) and v.strip() for k, v in link.items() if k in ("connectionString", "pbiModelDatabaseName")):
        return None
    return json.dumps(link, sort_keys=True)


def _unread_model(report: str | Path) -> Path | None:
    from vqs.pbir import unread_model_dir
    from vqs.source_paths import resolve_project_input

    try:
        return unread_model_dir(resolve_project_input(str(report), None)[0])
    except (OSError, ValueError):
        return None


def evaluate(report: str, model: str | None = None,
             config: dict[str, Any] | None = None, *, remote_model_ok: bool = False) -> dict[str, Any]:
    """Review one report revision; returns items or a blocked reason."""
    from vqs.config import default_config
    from vqs.pipeline import inspect_report, merge_review_facts, review_report
    from vqs.source_paths import resolve_project_input

    config = config if isinstance(config, dict) else default_config()
    try:
        report, model = resolve_project_input(report, model)
    except ValueError as exc:
        return {"status": "blocked", "reason": str(exc), "items": []}
    try:
        inspected = inspect_report(report, model, config, remote_model_ok=remote_model_ok)
    except (OverflowError, RecursionError):
        return {"status": "blocked", "items": [], "reason": "report source exceeds measurement limits"}
    if inspected["verdict"] == "blocked":
        return {"status": "blocked", "report": report, "items": [],
                "reason": "; ".join(inspected["blocked_reasons"]) or "inspect blocked"}
    facts = merge_review_facts(inspected["facts"], config)
    reviewed = review_report(facts, config)
    findings = reviewed.get("findings") or []
    if reviewed["verdict"] == "blocked" and not findings:
        # A review refused before producing findings proves nothing:
        # an empty item list must not read as "nothing new" (fail open).
        return {"status": "blocked", "report": report, "items": [],
                "reason": "review blocked: " + ("; ".join(
                    reviewed.get("blocked_reasons") or []) or "no findings")}
    geometry = _geometry(facts)
    if geometry["status"] != "ok":
        return {"status": "blocked", "report": report, "items": [],
                "reason": geometry["reason"]}
    from vqs.pbir import source_digest

    measured_source = (inspected.get("provenance") or {}).get("source_sha256")
    try:
        current_source = source_digest(Path(report))
    except OSError:
        current_source = None
    if not _is_digest(measured_source) or measured_source != current_source:
        return {"status": "blocked", "items": [], "reason": "report source changed during measurement"}
    coverage = facts.get("coverage", {}).get("issues", [])
    if any(issue.get("rule") == "visual_geometry_unproven" for issue in coverage
           if isinstance(issue, dict)):
        return {"status": "blocked", "items": [], "reason": "visible visual geometry is unproven"}
    from vqs.xray import xray_report

    xray = xray_report(report)
    if xray.get("status") == "blocked":
        return {"status": "blocked", "items": [], "reason": f"xray: {xray.get('reason')}"}
    if xray.get("source_sha256") != measured_source:
        return {"status": "blocked", "items": [], "reason": "report source changed during measurement"}
    result = {"status": "ok", "report": report, "verdict": reviewed["verdict"],
            "items": sorted(_items(findings, facts) + _xray_items(xray),
                            key=lambda item: item["subject"]),
            "geometry": geometry, "source_sha256": measured_source,
            "policy": _policy_identity(config)}
    issue = _validate_baseline_v2(result)
    if issue:
        return {"status": "blocked", "items": [], "reason": issue}
    return result


def load_baseline(path: Path, config: dict[str, Any] | None = None, *,
                  remote_model_ok: bool = False) -> dict[str, Any]:
    """A baseline report revision (dir/.pbip) or an emitted baseline JSON."""
    if path.is_file() and path.suffix.lower() == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"),
                              object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        except (OSError, ValueError, RecursionError) as exc:
            return {"status": "blocked", "reason": f"baseline unreadable: {exc}",
                    "items": []}
        if isinstance(data, dict) and data.get("schema") == LEGACY_BASELINE_SCHEMA:
            return {"status": "blocked", "items": [], "reason":
                    "v1 baseline lacks complete geometry; regenerate it from the base revision"}
        if isinstance(data, dict) and data.get("schema") == PRE_XRAY_BASELINE_SCHEMA:
            return {"status": "blocked", "items": [], "reason":
                    "v2 baseline predates xray findings; regenerate it with --emit-baseline"}
        if (not isinstance(data, dict) or data.get("schema") != BASELINE_SCHEMA
                or not isinstance(data.get("items"), list)
                or any(not isinstance(item, dict)
                       or not isinstance(item.get("subject"), str)
                       for item in data["items"])):
            return {"status": "blocked", "items": [],
                    "reason": f"baseline JSON must be {BASELINE_SCHEMA}"}
        issue = _validate_baseline_v2(data) or next(
            ("baseline drift magnitude is missing or malformed"
             for item in data["items"] if item["subject"].startswith("xray.drift.")
             and not _magnitude_ok(item.get("magnitude"))), None)
        if issue:
            return {"status": "blocked", "items": [], "reason": issue}
        return {"status": "ok", "items": data["items"], "report": data.get("report"),
                "geometry": data["geometry"], "source_sha256": data["source_sha256"],
                "policy": data["policy"]}
    # Same rules as the head: a different config would invent "new" and
    # "fixed" findings between identical revisions.
    return evaluate(str(path), None, config, remote_model_ok=remote_model_ok)


def compare(head: dict[str, Any], baseline: dict[str, Any] | None,
            waived: list[str] | None = None,
            acknowledged: list[str] | None = None) -> dict[str, Any]:
    """Classify head items as new / unchanged / waived; pure.

    ``waived`` (head-bound) may excuse any failing item. ``acknowledged``
    (base-bound) only excuses failing items the baseline already had.
    """
    known_items = ({item["subject"]: item for item in baseline["items"]}
                   if baseline is not None else {})
    known = set(known_items)
    allowed = set(waived or [])
    prior = set(acknowledged or []) & known
    severity = (_compare_geometry(head, baseline) if baseline is not None
                and "geometry" in head and "geometry" in baseline else [])
    regression = {item["subject"]: item for item in severity
                  if item["classification"] in ("new", "worsened")}
    new, unchanged, excused = [], [], []
    for item in head["items"]:
        if item["subject"] in regression:
            continue
        # A base-bound answer predates the worsening, so it cannot excuse it.
        worsened = item["subject"] in known and _drift_worsened(item, known_items[item["subject"]])
        if item["status"] == "fail" and (item["subject"] in allowed
                                        or (item["subject"] in prior and not worsened)):
            excused.append(item)
        elif baseline is not None and item["subject"] in known and not worsened:
            unchanged.append(item)
        else:
            new.append(item)
    fixed = sorted(known - {item["subject"] for item in head["items"]})
    for item in regression.values():
        if item["subject"] in allowed:
            excused.append(item)
        else:
            new.append(item)
    return {"new": new, "unchanged": unchanged, "waived": excused,
            "fixed": fixed, "geometry_changes": severity}


def _is_digest(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(
        char in "0123456789abcdef" for char in value)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key in baseline")
        obj[key] = value
    return obj


def _reject_constant(value: str) -> None:
    raise ValueError(f"unsupported numeric constant in baseline: {value}")


def _validate_baseline_v2(data: dict[str, Any]) -> str | None:
    if not _is_digest(data.get("source_sha256")):
        return "baseline source identity is missing or malformed"
    policy = data.get("policy")
    if (not isinstance(policy, dict) or policy.get("schema") != SCHEMA_VERSION
            or not _is_digest(policy.get("sha256"))):
        return "baseline policy identity is missing or malformed"
    geometry = data.get("geometry")
    if (not isinstance(geometry, dict)
            or geometry.get("status") != "ok"
            or geometry.get("semantics") != GEOMETRY_SEMANTICS
            or geometry.get("units") != GEOMETRY_UNITS
            or not isinstance(geometry.get("overflow"), list)
            or not isinstance(geometry.get("overlaps"), list)):
        return "baseline geometry is missing or uses unsupported semantics"
    if (type(geometry.get("visual_count")) is not int
            or type(geometry.get("pair_count")) is not int
            or geometry["visual_count"] != len(geometry["overflow"])
            or geometry["pair_count"] != len(geometry["overlaps"])):
        return "baseline geometry inventory is incomplete"
    visuals: dict[str, set[str]] = {}
    subjects = set()
    positive = {}
    for record in geometry["overflow"]:
        if not isinstance(record, dict):
            return "baseline overflow record is malformed"
        page, visual, edges = record.get("page"), record.get("visual"), record.get("edges")
        if (not isinstance(page, str) or not page or not isinstance(visual, str) or not visual
                or not isinstance(edges, dict) or set(edges) != set(_EDGES)
                or not all(_finite(n) for n in edges.values())):
            return "baseline overflow record is malformed"
        subject = f"{_OVERFLOW}|page={page}|visual={visual}"
        if record.get("subject") != subject or subject in subjects:
            return "baseline overflow subject is invalid or duplicate"
        subjects.add(subject)
        visuals.setdefault(page, set()).add(visual)
        if any(edges.values()):
            positive[subject] = _OVERFLOW
    expected_pairs = sum(len(ids) * (len(ids) - 1) // 2 for ids in visuals.values())
    if len(geometry["overlaps"]) != expected_pairs:
        return "baseline geometry is missing measured visual pairs"
    for record in geometry["overlaps"]:
        if not isinstance(record, dict):
            return "baseline overlap record is malformed"
        page, pair = record.get("page"), record.get("pair")
        if (not isinstance(page, str) or not isinstance(pair, list) or len(pair) != 2
                or not all(isinstance(visual, str) for visual in pair)
                or not _finite(record.get("area"))):
            return "baseline overlap record is malformed"
        a, b = pair
        subject = f"{_OVERLAP}|page={page}|pair={a}+{b}"
        if (record.get("subject") != subject or subject in subjects
                or a >= b or page not in visuals
                or a not in visuals[page] or b not in visuals[page]):
            return "baseline overlap subject is invalid or duplicate"
        subjects.add(subject)
        if record["area"]:
            positive[subject] = _OVERLAP
    items = data["items"]
    item_subjects = set()
    for item in items:
        subject, check, status = item.get("subject"), item.get("check"), item.get("status")
        if (not isinstance(subject, str) or not subject or subject in item_subjects
                or not isinstance(check, str) or not check or status not in _GATED):
            return "baseline finding is malformed or duplicate"
        if (check in (_OVERLAP, _OVERFLOW) or subject in positive) and (
                status != "fail" or positive.get(subject) != check):
            return "baseline geometry disagrees with failing findings"
        item_subjects.add(subject)
    if not positive.keys() <= item_subjects:
        return "baseline geometry is missing failing findings"
    return None


def _compare_geometry(head: dict[str, Any], baseline: dict[str, Any]) -> list[dict[str, Any]]:
    if head.get("policy") != baseline.get("policy"):
        raise ValueError("effective policy identity differs; regenerate the base baseline with the head policy")
    if head.get("geometry", {}).get("semantics") != baseline.get("geometry", {}).get("semantics"):
        raise ValueError("geometry measurement semantics differ")
    changes = []
    for kind, component in (("overflow", "edges"), ("overlaps", "area")):
        before = {r["subject"]: r for r in baseline["geometry"][kind]}
        after = {r["subject"]: r for r in head["geometry"][kind]}
        for subject in sorted(set(before) | set(after)):
            old, new = before.get(subject), after.get(subject)
            zero = dict.fromkeys(_EDGES, 0.0) if component == "edges" else 0.0
            old_values = old[component] if old is not None else zero
            new_values = new[component] if new is not None else zero
            old_seq = [old_values[k] for k in _EDGES] if component == "edges" else [old_values]
            new_seq = [new_values[k] for k in _EDGES] if component == "edges" else [new_values]
            if any(a > b for a, b in zip(new_seq, old_seq)):
                classification = "new" if all(v == 0 for v in old_seq) else "worsened"
            elif new_seq == old_seq:
                classification = "unchanged"
            else:
                classification = "fixed" if all(v == 0 for v in new_seq) else "improved"
            if classification == "unchanged" and not any(old_seq):
                continue
            record = {"subject": subject,
                      "check": _OVERFLOW if kind == "overflow" else _OVERLAP,
                      "status": "fail" if classification in ("new", "worsened") else "pass",
                      "classification": classification, "before": old_values,
                      "after": new_values,
                      "message": f"{subject}: {classification}; before={old_values}; after={new_values}"}
            identity = new if new is not None else old
            record.update({key: identity[key] for key in ("page", "visual", "pair")
                           if key in identity})
            changes.append(record)
    return changes


def _artifact(report: str | None, item: dict[str, Any], root: Path) -> str | None:
    if not report:
        return None
    base = Path(report)
    page, visual = item.get("page"), item.get("visual")
    pair = item.get("pair")
    if not visual and isinstance(pair, list) and pair and isinstance(pair[0], str):
        first_page, separator, first_visual = pair[0].partition("/")
        if separator:
            page, visual = first_page, first_visual
        elif page:
            visual = first_page
    # Report-wide items (cohorts, model checks) anchor on report.json so
    # code scanning and annotations always point at a real file.
    target = base / "definition" / "report.json"
    if isinstance(page, str) and page:
        target = base / "definition" / "pages" / page
        if isinstance(visual, str) and visual:
            target = target / "visuals" / visual / "visual.json"
        else:
            target = target / "page.json"
    try:
        return target.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return target.as_posix()


BLOCKED_RULE = "vqs.gate.blocked"


def _blocked_sarif_result(result: dict[str, Any]) -> dict[str, Any]:
    """One SARIF error describing why the gate could not compare."""
    reason = str(result.get("reason") or "gate blocked")
    return {
        "ruleId": BLOCKED_RULE, "level": "error", "baselineState": "new",
        "message": {"text": "vqs gate could not compare this revision, so "
                            "no regression claim is possible: " + reason},
        "partialFingerprints": {"vqsSubject/v1": hashlib.sha256(
            reason.encode("utf-8")).hexdigest()},
        "properties": {"subject": BLOCKED_RULE, "status": "blocked"}}


def sarif(result: dict[str, Any], root: Path) -> dict[str, Any]:
    """SARIF 2.1.0 log: new items as errors, unchanged/waived as notes.

    A blocked gate still produces a log: missing evidence is the most
    severe outcome, so CI must see an annotation for it rather than an
    empty file or none at all.
    """
    report = result.get("report")
    rules: dict[str, dict[str, Any]] = {}
    results = []
    if result.get("verdict") == "blocked" or "new" not in result:
        rules[BLOCKED_RULE] = {
            "id": BLOCKED_RULE,
            "shortDescription": {"text": "vqs gate blocked: evidence missing"},
            "helpUri": "https://github.com/analienx/visual-quality-system/blob/main/docs/OWNER_DECISIONS_AND_PR_GATE.md"}
        return {"$schema": SARIF_SCHEMA, "version": "2.1.0", "runs": [{
            "tool": {"driver": {
                "name": "vqs", "version": __version__,
                "informationUri": "https://github.com/analienx/visual-quality-system",
                "rules": [rules[BLOCKED_RULE]]}},
            "results": [_blocked_sarif_result(result)]}]}
    for state, items, level in (("new", result["new"], "error"),
                                ("unchanged", result["unchanged"], "note"),
                                ("unchanged", result["waived"], "none")):
        for item in items:
            rules.setdefault(item["check"], {
                "id": item["check"],
                "shortDescription": {"text": item["check"]},
                "helpUri": "https://github.com/analienx/visual-quality-system/blob/main/docs/CLI.md"})
            entry: dict[str, Any] = {
                "ruleId": item["check"], "level": level,
                "baselineState": ("updated" if item.get("classification") == "worsened"
                                  else state),
                "message": {"text": item["message"]
                            + (" (owner waiver)" if level == "none" else "")},
                "partialFingerprints": {"vqsSubject/v1": hashlib.sha256(
                    item["subject"].encode("utf-8")).hexdigest()},
                "properties": {"subject": item["subject"],
                               "status": item["status"],
                               **({"classification": item["classification"],
                                   "before": item["before"], "after": item["after"]}
                                  if "classification" in item else {})}}
            uri = _artifact(report, item, root)
            if uri:
                entry["locations"] = [{"physicalLocation": {
                    "artifactLocation": {"uri": uri}}}]
            results.append(entry)
    return {"$schema": SARIF_SCHEMA, "version": "2.1.0", "runs": [{
        "tool": {"driver": {
            "name": "vqs", "version": __version__,
            "informationUri": "https://github.com/analienx/visual-quality-system",
            "rules": [rules[key] for key in sorted(rules)]}},
        **({"properties": {"model": result["model"]}} if "model" in result else {}),
        "results": results}]}


def github_annotations(result: dict[str, Any], root: Path) -> list[str]:
    """``::error`` workflow commands, one per new item (or one if blocked).

    The runner reads the command name up to the first space, so the
    properties must follow ``::error `` after a space; ``::error,title=``
    is an unknown command that GitHub prints as plain log text.
    """
    def escape(text: str) -> str:
        return (text.replace("%", "%25").replace("\r", "%0D")
                .replace("\n", "%0A"))

    def prop(text: str) -> str:
        return escape(text).replace(":", "%3A").replace(",", "%2C")

    def command(properties: list[str], message: str) -> str:
        return f"::error {','.join(properties)}::{escape(message)}"

    if result.get("verdict") == "blocked" or "new" not in result:
        return [command([f"title={prop(BLOCKED_RULE)}"],
                        str(result.get("reason") or "gate blocked"))]
    lines = [f"::notice title=vqs gate::model {escape(result['model'])}"] if "model" in result else []
    for item in result["new"]:
        uri = _artifact(result.get("report"), item, root)
        properties = [f"file={prop(uri)}"] if uri else []
        properties.append(f"title={prop(item['check'])}")
        lines.append(command(properties, item["message"]))
    return lines


@accepts_pbix("head", "baseline", "style",
              blocked=lambda reason: {"tool": "vqs.gate", "verdict": "blocked", "reason": reason})
def run(head: str, *, baseline: Path | None = None, model: str | None = None,
        decisions: Any = None, config: dict[str, Any] | None = None,
        style_only: bool = False, style: str | Path | None = None) -> dict[str, Any]:
    """Full gate: verdict pass (nothing new), fail (new items) or blocked.

    Against a baseline report the change's meaning is checked too; ``style_only`` also fails on
    changed fields, filters, sorting, visuals or model, for work that should only change styling.
    ``style`` (from ``vqs learn``) fails colours outside the house style, or only new ones with a baseline.
    """
    from vqs.repair.decisions import load as load_answers

    waived: list[str] = []
    waiver_source = None
    if decisions is not None:
        answers, issues = load_answers(decisions)
        if issues:
            return {"tool": "vqs.gate", "verdict": "blocked",
                    "reason": "decision answers rejected: " + "; ".join(issues)}
        assert answers is not None
        waiver_source = answers["source_sha256"]
        waived = [entry["decision_id"] for entry in answers["answers"]
                  if entry["option"] == "accept"]
    online = _online_model(head) if baseline is not None and model is None else None
    same_online = online is not None and online == _online_model(baseline)
    unread = baseline is not None and model is None and all(_unread_model(r) for r in (head, baseline))
    head_eval = evaluate(head, model, config, remote_model_ok=same_online or unread)
    if head_eval["status"] != "ok":
        return {"tool": "vqs.gate", "verdict": "blocked",
                "reason": "head: " + head_eval["reason"]}
    base_eval = None
    if baseline is not None:
        base_eval = load_baseline(baseline, config, remote_model_ok=same_online or unread)
        if base_eval["status"] != "ok":
            return {"tool": "vqs.gate", "verdict": "blocked",
                    "reason": "baseline: " + base_eval["reason"]}
    meaning: dict[str, Any] = {"status": "not_checked", "notes": [],
                               "reason": "needs a baseline report, not a stored JSON or no baseline"}
    if base_eval is not None and "verdict" in base_eval:
        try:
            meaning = _meaning(head, model, head_eval, str(baseline), base_eval, style_only)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            return {"tool": "vqs.gate", "verdict": "blocked", "reason": f"meaning check: {exc}"}
    elif style_only:
        return {"tool": "vqs.gate", "verdict": "blocked", "reason": "style-only " + meaning["reason"]}
    if style is not None:
        from vqs.learn import load_style, off_style

        try:
            house = load_style(style)
            if base_eval is not None and "verdict" not in base_eval:
                raise ValueError("needs a baseline report, not a stored JSON")
            for side in (head_eval, base_eval):
                if side is not None:
                    side["items"] += [{
                        "subject": ":".join(filter(None, ("style.off_style_colour", f["page"], f["visual"], f["colour"]))),
                        "check": "style.off_style_colour", "status": "fail", "page": f["page"], "visual": f["visual"],
                        "message": f"{f['colour']} ({f['role'] or 'colour'}) is not in the house style of "
                                   f"{house.get('learnedFrom')}"} for f in off_style(side["report"], house)]
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            return {"tool": "vqs.gate", "verdict": "blocked", "reason": f"style check: {exc}"}
    # Waivers name decision ids bound to a reviewed revision; map them to
    # subjects through that revision's own decisions so stale ids do nothing.
    head_matched = _waived_subjects(head_eval, waived, waiver_source)
    # Answers usually come from the owner's run on the *base* (the PR head
    # is the candidate built from them). Those may acknowledge only findings
    # that already existed there and still exist: a new finding did not
    # exist when the owner answered. Stored JSON baselines carry no reviewed
    # source, so they verify nothing and acknowledge nothing.
    base_matched = (_waived_subjects(base_eval, waived, waiver_source)
                    if base_eval is not None and "verdict" in base_eval else {})
    try:
        result = compare(head_eval, base_eval, sorted(set(head_matched.values())),
                         acknowledged=sorted(set(base_matched.values())))
    except ValueError as exc:
        return {"tool": "vqs.gate", "verdict": "blocked",
                "reason": str(exc)}
    verdict = "fail" if result["new"] else "pass"
    stale = len(set(waived) - set(head_matched) - set(base_matched))
    from vqs.repair.decisions import decision_id

    # The id an owner's head-bound `accept` answer must name to excuse a new finding.
    for item in result["new"]:
        if item.get("status") == "fail":
            item["decision_id"] = decision_id(item["subject"], head_eval["source_sha256"],
                                              head_eval["policy"]["sha256"])
    return {"tool": "vqs.gate", "verdict": verdict,
            "report": head_eval["report"],
            "source_sha256": head_eval["source_sha256"],
            "policy": head_eval["policy"], "geometry": head_eval["geometry"],
            "baseline": (base_eval or {}).get("report"),
            "meaning": meaning,
            **({"model": "not checked: both reports name the same online model"} if same_online else
               {"model": "compared as a whole: VQS does not read inside a .pbix or model.bim data model"} if unread else {}),
            "head_verdict": head_eval["verdict"],
            "counts": {key: len(result[key]) for key in
                       ("new", "unchanged", "waived", "fixed")},
            **result,
            "unmatched_waivers": stale,
            "note": ("static source gate; not native Desktop, G2/G4 or G6 "
                     "acceptance")}


def _meaning(head: str, model: str | None, head_eval: dict[str, Any], base: str,
             base_eval: dict[str, Any], style_only: bool) -> dict[str, Any]:
    """Add meaning problems to the head's items (so waivers apply); return the notes."""
    from vqs.check import RULES, added
    from vqs.meaning import compare as compare_meaning
    from vqs.source_paths import resolve_project_input

    models = [Path(m) if m else None for m in (resolve_project_input(base, None)[1], resolve_project_input(head, model)[1])]
    found = compare_meaning(base_eval["report"], head_eval["report"],
                            models[0] or _unread_model(base), models[1] or _unread_model(head))
    # Units, decimals and a scale that turns with dark mode are styling: worth a note, never a style-only failure.
    kept = [n for n in found["notes"] if not style_only or n["rule"] in ("number_format_changed", "scale_turned_with_page")]
    failing = found["problems"] + [n for n in found["notes"] if n not in kept]
    head_eval["items"] += [{
        "subject": ":".join(filter(None, (f"meaning.{f['rule']}", f["page"], f["visual"]))),
        "check": f"meaning.{f['rule']}", "status": "fail", "page": f["page"], "visual": f["visual"],
        "message": f"meaning.{f['rule']}: {f['message']}"[:600]} for f in failing]
    head_eval["items"] += [{
        "subject": f"meaning.readers.{rule}:{place}", "check": f"meaning.readers.{rule}", "status": "fail", "page": None, "visual": None,
        "message": f"{place}. {RULES[rule][0]}. Fix: {RULES[rule][1]}"[:600]}
        for rule, place in added((Path(base_eval["report"]), models[0]), (Path(head_eval["report"]), models[1]))]
    return {"status": "checked", "notes": [n["message"] for n in kept], **({"formulas": found["formulas"]} if found["formulas"] else {})}


def compact(result: dict[str, Any], limit: int = 50) -> dict[str, Any]:
    """The short result people and agents read."""
    out = {key: result[key] for key in ("tool", "verdict", "reason", "report", "baseline",
                                        "counts", "unmatched_waivers", "model", "note") if key in result}
    if "meaning" in result:
        notes = result["meaning"]["notes"]
        out["meaning"] = {**result["meaning"], "notes": notes[:limit], "notes_total": len(notes)}
        if formulas := result["meaning"].get("formulas"):
            out["meaning"] |= {"formulas": formulas[:limit], "formulas_total": len(formulas)}
    out["new"] = [{key: item[key] for key in (
        "check", "subject", "message", "classification", "before", "after", "decision_id")
        if key in item} for item in result.get("new", [])][:limit]
    out["fixed"] = result.get("fixed", [])[:limit]
    return out


def render_text(result: dict[str, Any], most: int = 12) -> str:
    """The same in a few lines; expects the result of `compact`."""
    if result["verdict"] not in ("pass", "fail"):
        return f"BLOCKED, not a pass: {result.get('reason') or 'could not be checked'}"
    meaning, lines = result.get("meaning") or {}, []

    def part(rows: list[str], total: int) -> None:
        lines.extend(f"- {row}" for row in rows[:most])
        if total > most:
            lines.append(f"- and {total - most} more: --format json lists them")

    count = int((result.get("counts") or {}).get("new", len(result.get("new", []))))
    lines.append(f"{'PASS' if result['verdict'] == 'pass' else 'FAIL'}: {count} new problem{'s' * (count != 1)}")
    part([item["message"] + (f" (decision_id {item['decision_id']})" if item.get("decision_id") else "") for item in result.get("new", [])], count)
    if formulas := meaning.get("formulas"):
        lines.append("Changed formulas, tell the person:")
        part([f"{row['formula']}: {row['was']} -> {row['now']}; seen in {', '.join(row['shown_on']) or 'no visual'}" for row in formulas],
             meaning["formulas_total"])
    if notes := meaning.get("notes"):
        lines.append("Also changed:")
        part(notes, meaning["notes_total"])
    if result.get("model"):
        lines.append(f"Data model {result['model']}")
    if stale := result.get("unmatched_waivers"):
        lines.append(f"Accepted findings that match nothing here: {stale if isinstance(stale, int) else len(stale)}")
    return "\n".join(lines)


def _waived_subjects(evaluated: dict[str, Any], waived: list[str],
                     source: str | None,
                     ) -> dict[str, str]:
    """``{decision_id: subject}`` for answers bound to this reviewed revision.

    Decision ids embed the exact reviewed source digest, so waivers written
    for another revision match nothing and excuse nothing (fail closed).
    """
    if not waived or source != evaluated.get("source_sha256"):
        return {}
    from vqs.repair.decisions import decision_id

    policy = evaluated["policy"]["sha256"]
    by_id = {decision_id(item["subject"], source, policy): item["subject"]
             for item in evaluated["items"] if item["status"] == "fail"}
    return {ident: by_id[ident] for ident in waived if ident in by_id}
