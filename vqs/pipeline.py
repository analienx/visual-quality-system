"""End-to-end offline check pipeline: measured facts to sealed verdict.

Wires design rules (WP-06, issue #11), story oracles (WP-10, issue #15),
DOCX structure inspection (WP-08 static half, issue #13), and TMDL
model/binding checks (WP-05 subset, issue #10) into one command: load a
measured-facts document, run every requested rule, oracle, document,
and model check, aggregate without coercing ``unknown`` into ``pass``,
and seal the run manifest. Unknown rule IDs, malformed entries, and
missing facts block — never pass, never crash.

The tool engine below (``inspect_report``, ``review_report``,
``propose_candidates``, ``repair_candidate``, ``verify_candidate``,
``run_status_report``, ``render_report``) is the one local engine
behind both the CLI and the optional stdio MCP server: same functions,
same envelope, same verdicts. Engine entry points never raise on bad
input; they return blocked envelopes.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from . import design_rules
from .data.tmdl import check_bindings, check_freshness, inventory_model, require_rls_identity
from .stories.oracles import ambiguity_check, oracle_matches


def _axis(params: dict[str, Any]) -> dict:
    return design_rules.axis_display_distinctness(
        params.get("numeric_ticks"), params.get("displayed_labels"))


def _contrast(params: dict[str, Any]) -> dict:
    readings = params.get("readings")
    if isinstance(readings, list):
        readings = [reading for reading in readings
                    if isinstance(reading, dict)]
    else:
        readings = None
    return design_rules.text_contrast(
        params.get("foreground"), params.get("background"),
        large_text=bool(params.get("large_text", False)),
        readings=readings)


def _catspace(params: dict[str, Any]) -> dict:
    return design_rules.category_axis_space(
        params.get("label_widths_px"), params.get("available_width_px"),
        gap_px=params.get("gap_px", 8))


def _palette(params: dict[str, Any]) -> dict:
    return design_rules.palette_semantic_consistency(
        params.get("assignments"), params.get("declared_overrides"))


def _units(params: dict[str, Any]) -> dict:
    return design_rules.cross_page_metric_units(params.get("readings"))


def _consistency(params: dict[str, Any]) -> dict:
    return design_rules.format_declaration_consistency(params.get("readings"))


def _dup_grain(params: dict[str, Any]) -> dict:
    return design_rules.insight_no_duplicate_grain(
        params.get("visuals"), comparison_contract=params.get("comparison_contract"))


def _tree_dims(params: dict[str, Any]) -> dict:
    return design_rules.decomposition_tree_dimensions(params.get("trees"))


def _map_binding(params: dict[str, Any]) -> dict:
    return design_rules.map_location_binding(params.get("maps"))


def _xdup_grain(params: dict[str, Any]) -> dict:
    return design_rules.insight_no_cross_page_duplicate_grain(
        params.get("visuals"), comparison_contract=params.get("comparison_contract"))


def _overlap(params: dict[str, Any]) -> dict:
    return design_rules.layout_no_visual_overlap(params.get("visuals"))


def _within_page(params: dict[str, Any]) -> dict:
    return design_rules.layout_visuals_within_page(params.get("pages"))


def _composition(params: dict[str, Any], *, kpi_height: bool = False) -> dict:
    return design_rules.layout_composition(
        params.get("pages"), kpi_row_height_15_percent=kpi_height)


def _map_labels(params: dict[str, Any]) -> dict:
    return design_rules.chart_map_location_labels(params.get("maps"))


RULES = {
    "axis.display_values_not_distinct": _axis,
    "typography.text_contrast": _contrast,
    "axis.category_label_space": _catspace,
    "palette.semantic_consistency": _palette,
    "encoding.metric_unit_consistency": _units,
    "typography.format_declaration_consistency": _consistency,
    "insight.no_duplicate_grain": _dup_grain,
    "chart.decomposition_tree_dimensions": _tree_dims,
    "chart.map_location_binding": _map_binding,
    "insight.no_cross_page_duplicate_grain": _xdup_grain,
    "layout.no_visual_overlap": _overlap,
    "layout.visuals_within_page": _within_page,
    "layout.composition": _composition,
    "chart.map_location_labels": _map_labels,
}


def _normalize(status: str) -> str:
    """Map rule/oracle outcomes onto pass/fail/blocked; unknowns block."""
    if status == "pass" or status == "answerable":
        return "pass"
    if status == "fail":
        return "fail"
    return "blocked"


def _run_oracle(entry: Any) -> dict:
    if not isinstance(entry, dict):
        return {"verdict": "blocked", "reason": "Oracle entry is not an object"}
    try:
        if "question" in entry:
            return ambiguity_check(entry.get("question"), entry.get("known_measures"),
                                   entry.get("known_targets"))
        if "oracle_scope" in entry or "run_scope" in entry:
            return oracle_matches(entry.get("oracle_scope", ""), entry.get("run_scope", ""))
    except (TypeError, ValueError, AttributeError, KeyError) as exc:
        return {"verdict": "blocked", "reason": f"Unusable oracle entry: {type(exc).__name__}"}
    return {"verdict": "blocked", "reason": "Oracle entry names no question or scope pair"}


def _run_rule(runner: Any, rule_id: str, params: Any) -> dict:
    """Run one rule; unusable params block instead of raising."""
    if runner is None or not isinstance(params, dict):
        return {"rule_id": rule_id, "status": "unknown",
                "evidence": {"reason": "Unknown rule or non-object params"}}
    try:
        return runner(params)
    except (TypeError, ValueError, AttributeError, KeyError) as exc:
        return {"rule_id": rule_id, "status": "unknown",
                "evidence": {"reason": f"Unusable rule params: {type(exc).__name__}"}}


def _run_model(entry: Any) -> dict:
    """Check one semantic-model entry; see module docstring for the mapping.

    Inventory availability problems (missing/unreadable model) block;
    malformed declarations, unresolvable bindings, and stale snapshots
    fail; measures without expressions block for a live authorized query.
    An entry that verifies nothing blocks instead of passing vacuously.
    """
    if not isinstance(entry, dict) or not entry.get("model_dir"):
        return {"verdict": "blocked", "reason": "Model entry needs a model_dir"}
    try:
        inventory = inventory_model(Path(entry["model_dir"]))
    except (OSError, ValueError, TypeError) as exc:
        return {"verdict": "blocked",
                "reason": f"Unreadable model: {type(exc).__name__}"}
    checks: list[dict[str, Any]] = []
    for issue in inventory.get("issues", []):
        blocked = issue.get("rule") in ("no_model", "unreadable_model_file")
        checks.append({"rule": issue.get("rule", "?"),
                       "status": "blocked" if blocked else "fail",
                       "detail": issue})
    bindings = entry.get("bindings", [])
    if not isinstance(bindings, list):
        return {"verdict": "blocked", "reason": "Model bindings are not a list",
                "checks": checks}
    checks.extend(check_bindings(bindings, inventory))
    freshness = entry.get("freshness")
    if freshness is not None:
        if not isinstance(freshness, dict):
            return {"verdict": "blocked",
                    "reason": "Model freshness is not an object", "checks": checks}
        checks.append(check_freshness(str(freshness.get("bound_sha256", "")),
                                      str(freshness.get("current_sha256", "")),
                                      str(freshness.get("label", "model"))))
    if "rls_role" in entry:
        checks.append(require_rls_identity(entry.get("rls_role", "")))
    if not checks:
        return {"verdict": "blocked", "reason": "Model entry verifies nothing",
                "checks": []}
    if any(check.get("status") == "fail" for check in checks):
        return {"verdict": "fail", "checks": checks}
    if any(check.get("status") != "pass" for check in checks):
        return {"verdict": "blocked", "checks": checks}
    return {"verdict": "pass", "checks": checks}





_NON_BLOCKING_COVERAGE = frozenset({
    "model_reference_absent",
    # D01: the legacy index is honored in full; the flag is provenance,
    # not a gap.
    "legacy_pages_index",
})


def _coverage_location(issue: dict) -> str:
    parts = [str(issue[key]) for key in ("page", "visual") if issue.get(key)]
    return "/".join(parts)


def _blocking_coverage(issues: Any) -> list[dict]:
    """Coverage issues that must block approval (F09).

    Absence of a model claim is informative, not a defect; every other
    coverage issue (malformed/missing sources, unproven geometry,
    dangling references) blocks with its source IDs.
    """
    if not isinstance(issues, list):
        return []
    return [issue for issue in issues
            if isinstance(issue, dict)
            and issue.get("rule") not in _NON_BLOCKING_COVERAGE]


def _coverage_reason(issue: dict) -> str:
    location = _coverage_location(issue)
    where = f" at {location}" if location else ""
    reason = f"{issue.get('rule', 'unknown')}{where} blocks approval"
    if issue.get("rule") == "model_reference_unresolved" and issue.get("detail"):
        reason += (f" ({issue['detail']}). The report's semantic model is not where definition.pbir points. "
                   "If this is a copy, copy the whole project folder, not only the .Report folder")
    return reason


def run_check(facts: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run every requested check; anything unknown or malformed blocks."""
    from .config import effective_policy

    findings: list[dict[str, Any]] = []
    rules = facts.get("rules", {})
    if not isinstance(rules, dict):
        findings.append({"check": "rules", "status": "blocked",
                         "reason": "facts.rules is not an object"})
        rules = {}
    policy = effective_policy(config)
    for rule_id, params in rules.items():
        if (rule_id == "typography.format_declaration_consistency"
                and not policy["peer_typography_consistency"]):
            continue
        runner = RULES.get(rule_id)
        if rule_id == "layout.composition":
            runner = lambda value: _composition(
                value, kpi_height=policy["kpi_row_height_15_percent"])
        detail = _run_rule(runner, rule_id, params)
        status = _normalize(detail.get("status", "unknown"))
        findings.append({"check": rule_id, "status": status, "detail": detail})
    oracles = facts.get("oracles", [])
    if not isinstance(oracles, list):
        findings.append({"check": "oracles", "status": "blocked",
                         "reason": "facts.oracles is not a list"})
        oracles = []
    for index, entry in enumerate(oracles):
        detail = _run_oracle(entry)
        status = _normalize(detail.get("verdict", "blocked"))
        findings.append({"check": f"oracle:{index}", "status": status, "detail": detail})
    models = facts.get("models", [])
    if not isinstance(models, list):
        findings.append({"check": "models", "status": "blocked",
                         "reason": "facts.models is not a list"})
        models = []
    for index, entry in enumerate(models):
        detail = _run_model(entry)
        status = _normalize(detail.get("verdict", "blocked"))
        findings.append({"check": f"model:{index}", "status": status,
                         "detail": detail})
    coverage = facts.get("coverage", {})
    raw_issues = (coverage.get("issues", [])
                  if isinstance(coverage, dict) else [])
    if not isinstance(raw_issues, list):
        findings.append({"check": "coverage", "status": "blocked",
                         "reason": "facts.coverage.issues is not a list"})
    else:
        for issue in raw_issues:
            if not isinstance(issue, dict):
                findings.append({"check": "coverage", "status": "blocked",
                                 "reason": "coverage issue is not an object"})
                continue
            if issue.get("rule") in _NON_BLOCKING_COVERAGE:
                continue
            rule = issue.get("rule", "unknown")
            findings.append({"check": f"coverage:{rule}", "status": "blocked",
                             "reason": _coverage_reason(issue),
                             "detail": issue})
    if any(finding["status"] == "fail" for finding in findings):
        verdict = "fail"
    elif not findings or any(finding["status"] == "blocked" for finding in findings):
        verdict = "blocked"
    else:
        verdict = "pass"
    return {"verdict": verdict, "findings": findings}


TOOL_SCHEMA_VERSION = "vqs.tool/1"



_SEVERITY = {"fail": "error", "blocked": "warning", "pass": "info"}


def _atomic_finding(finding: dict[str, Any]) -> dict[str, Any]:
    """Adapt a pipeline finding to the atomic tool shape.

    Severity follows the status (fail/error, blocked/warning,
    pass/info); location carries page/visual only when the evidence
    proves them; ``recipes`` stays empty until the repair lane
    supplies supported recipes — never invented here.
    """
    status = finding.get("status", "blocked")
    detail = finding.get("detail")
    detail = detail if isinstance(detail, dict) else {}
    evidence = detail.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    page = detail.get("page", evidence.get("page"))
    visual = detail.get("visual", evidence.get("visual"))
    visuals = detail.get("visuals", evidence.get("visuals"))
    location: dict[str, Any] = {}
    if isinstance(page, str) and page:
        location["page"] = page
    if isinstance(visual, str) and visual:
        location["visual"] = visual
    if isinstance(visuals, list) and visuals:
        location["visuals"] = [v for v in visuals if isinstance(v, str)]
    return {"check": finding.get("check", "?"),
            "status": status if status in _SEVERITY else "blocked",
            "severity": _SEVERITY.get(status, "warning"),
            "location": location or None,
            "evidence_basis": detail,
            "recipes": []}


def _envelope(tool: str, verdict: str, *,
              run_id: str | None = None, run_dir: str | None = None,
              scope: str = "static",
              coverage: dict[str, Any] | None = None,
              findings: list[dict[str, Any]] | None = None,
              evidence: list[dict[str, Any]] | None = None,
              blocked_reasons: list[str] | None = None,
              next_actions: list[str] | None = None,
              provenance: dict[str, Any] | None = None,
              extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the standard tool envelope shared by CLI and MCP."""
    doc: dict[str, Any] = {
        "schema_version": TOOL_SCHEMA_VERSION,
        "tool": tool,
        "run_id": run_id,
        "run_dir": run_dir,
        "scope": scope,
        "verdict": verdict if verdict in ("pass", "fail", "blocked") else "blocked",
        "coverage": coverage if isinstance(coverage, dict) else {},
        "findings": [_atomic_finding(f) if isinstance(f, dict) else
                     {"check": "?", "status": "blocked", "severity": "warning",
                      "location": None, "evidence_basis": {},
                      "recipes": []} for f in (findings or [])],
        "evidence": evidence or [],
        "blocked_reasons": blocked_reasons or [],
        "next_actions": next_actions or [],
        "provenance": provenance if isinstance(provenance, dict) else {},
    }
    doc.update(extra or {})
    return doc


def blocked_envelope(tool: str, reasons: list[str], *,
             scope: str = "static",
             next_actions: list[str] | None = None,
             provenance: dict[str, Any] | None = None,
             run_id: str | None = None,
             run_dir: str | None = None,
             extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return _envelope(tool, "blocked", run_id=run_id, run_dir=run_dir,
                     scope=scope, blocked_reasons=list(reasons),
                     next_actions=list(next_actions or []),
                     provenance=provenance, extra=extra)


def _model_digest(model_dir: str | None) -> str | None:
    """Hash sorted TMDL bytes under a model dir; None when absent/empty."""
    if not model_dir:
        return None
    try:
        root = Path(model_dir)
        files = sorted(p for p in root.rglob("*.tmdl") if p.is_file()
                       and not p.is_symlink())
    except OSError:
        return None
    if not files:
        return None
    digest = hashlib.sha256()
    for path in files:
        try:
            content = path.read_bytes()
        except OSError:
            return None
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    return digest.hexdigest()


def _source_provenance(report_dir: str | None,
                       model_dir: str | None) -> tuple[dict[str, Any], list[str]]:
    """Provenance digests for report/model sources; (provenance, issues)."""
    provenance: dict[str, Any] = {"source_sha256": None,
                                  "model_sha256": None}
    issues: list[str] = []
    if report_dir:
        try:
            from .pbir import source_digest

            provenance["source_sha256"] = source_digest(Path(report_dir))
        except OSError as exc:
            issues.append(f"unreadable report: {type(exc).__name__}: {exc}")
    if model_dir:
        digest = _model_digest(model_dir)
        if digest is None:
            issues.append(f"unreadable model: {model_dir}")
        provenance["model_sha256"] = digest
    return provenance, issues




def inspect_report(report_dir: str, model_dir: str | None = None,
                   config: dict[str, Any] | None = None, *, remote_model_ok: bool = False) -> dict[str, Any]:
    """Measure check-ready facts for a report; envelope with ``facts``.

    ``remote_model_ok``: the caller proved both reports it compares name the same online model or have a model.bim it compares as a file,
    and says in its result that the model itself was not checked.

    ``config`` supplies provenance context only (no rule thresholds in
    this lane). Never raises on bad input.
    """
    from .config import default_config, effective_policy, policy_sha256, style_policy_issues
    from .powerbi.measure import measure_report

    config = config if isinstance(config, dict) else default_config()
    config_issues = style_policy_issues(config)
    if config_issues:
        return blocked_envelope("vqs.inspect", config_issues)
    if not isinstance(report_dir, str) or not report_dir:
        return blocked_envelope("vqs.inspect", ["report_dir must be a nonempty path"])
    if model_dir is not None and not isinstance(model_dir, str):
        return blocked_envelope("vqs.inspect", ["model_dir must be a string path"])
    provenance, issues = _source_provenance(report_dir, model_dir)
    if issues:
        return blocked_envelope("vqs.inspect", issues, provenance=provenance,
                        next_actions=["fix the unreadable sources and retry"])
    try:
        facts = measure_report(report_dir, model_dir)
    except (OSError, ValueError) as exc:
        return blocked_envelope("vqs.inspect", [f"unreadable report: {exc}"],
                        provenance=provenance,
                        next_actions=["fix the unreadable sources and retry"])
    provenance["config_schema"] = (config or {}).get("schema_version")
    provenance["effective_policy"] = effective_policy(config)
    provenance["effective_policy_sha256"] = policy_sha256(config)
    coverage = facts.get("coverage", {})
    raw_issues = (coverage.get("issues", [])
                  if isinstance(coverage, dict) else [])
    blockers = _blocking_coverage(raw_issues)
    if remote_model_ok:
        blockers = [b for b in blockers if b.get("rule") not in ("model_reference_remote", "model_reference_unread")]
    if blockers:
        parsed = (coverage.get("parsed_pages", "?"),
                  coverage.get("parsed_visuals", "?"))
        reasons = [
            (f"coverage: {parsed[0]} pages / {parsed[1]} visuals measured; "
             f"{len(blockers)} blocking coverage issues"),
            *(_coverage_reason(issue) for issue in blockers)]
        blocked = blocked_envelope(
            "vqs.inspect", reasons, provenance=provenance,
            next_actions=["fix the coverage gaps and retry"])
        blocked["facts"] = facts
        blocked["coverage"] = coverage if isinstance(coverage, dict) else {}
        return blocked
    return _envelope("vqs.inspect", "pass",
                     coverage=facts.get("coverage", {}),
                     provenance=provenance,
                     next_actions=["review the facts with vqs.review"],
                     extra={"facts": facts})







def merge_review_facts(facts: dict[str, Any],
                       config: dict[str, Any]) -> dict[str, Any]:
    """Merge configured questions/oracles into review facts (deterministic).

    Shared by ``review_report`` and the ``vqs.run`` coordinator so both
    seal the identical merged document and digest. Config oracles pass
    through unfiltered: malformed entries must block in ``_run_oracle``,
    never vanish here.
    """
    merged = dict(facts)
    oracles = list(merged.get("oracles", [])) if isinstance(
        merged.get("oracles", []), list) else []
    questions = config.get("questions", [])
    for question in questions if isinstance(questions, list) else [questions]:
        oracles.append({"question": question} if isinstance(question, str)
                       else question)
    extra_oracles = config.get("oracles", [])
    oracles.extend(extra_oracles if isinstance(extra_oracles, list)
                   else [extra_oracles])
    if oracles:
        merged["oracles"] = oracles
    return merged


def review_report(facts: Any, config: dict[str, Any]) -> dict[str, Any]:
    """Review measured facts; never raises on bad input."""
    from .config import style_policy_issues

    issues = style_policy_issues(config)
    if not isinstance(facts, dict):
        issues = [*issues, "facts must be an object"]
    if issues:
        return blocked_envelope("vqs.review", issues)
    result = run_check(facts, config)
    return _envelope("vqs.review", result["verdict"], coverage=facts.get("coverage", {}),
                     findings=result["findings"])










































