"""Agent-facing source design and candidate repair. No implicit capture or promotion."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

from vqs.compact_result import _displayable
from vqs.pbir import source_digest
from vqs.pipeline import repair_candidate, verify_candidate
from vqs.premium import audit as premium_audit
from vqs.repair.padding_repair import _title_findings, build_design_plan
from vqs.repair.spacing_repair import (
    _compare_layout_maps,
    _finding_magnitude,
    _finding_map,
    compare_candidate_layout,
)
from vqs.review.findings import unify_findings
from vqs.run_store import _has_link
from vqs.triage import _report_input, analyze
from vqs.visual.qa_orchestrator import run_visual_qa
from vqs.visual.spacing_audit import audit_report_spacing

BUDGET = 4096


def _bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _safe(value, limit=140):
    return value if isinstance(value, str) and len(value.encode("utf-8")) <= limit and _displayable(value) else None


def _rank(f):
    # Failures before advice; meaningful layout/content signals before
    # cosmetic near-misses. Never infer that a measurement is owner intent.
    category = f.get("category")
    subtype = f.get("subtype")
    priority = {"visual_integrity": 0, "source_fidelity": 0, "text_clipping": 1,
                "legibility_contrast": 1, "table_overflow": 1, "internal_padding": 2,
                "outer_layout": 3}.get(category, 4)
    if subtype == "edge_alignment_drift":
        priority = 5
    return ({"fail": 0, "blocked": 1, "review": 2}.get(f.get("severity"), 3),
            priority, -_finding_magnitude(f), str(f.get("finding_key")))


def _action(finding):
    fallback = {
        "title_format_unit_mismatch": "Check the declared title unit against the bound measure format; preserve business meaning.",
        "zero_framed_padding": "Inspect the framed visual's title, labels and content spacing in a current render.",
        "peer_size_inconsistency": "Match comparable peer sizes only where content space and hierarchy are preserved.",
        "edge_alignment_drift": "Align comparable peers to a coherent existing edge; verify adjacent visuals.",
    }
    advice = _safe(finding.get("remediation_hint"), 240) or fallback.get(finding.get("subtype"))
    # State the observed discrepancy, not just a generic recommendation.
    # Only known numeric fields are copied; raw report strings stay local.
    measured = finding.get("measured_discrepancy") or {}
    fields = (("gap_px", "gap"), ("min_gutter_px", "reference minimum"),
              ("delta_px", "drift"), ("spread_px", "spread"),
              ("declared_px", "declared padding"), ("limit_px", "reference limit"),
              ("overlap_px", "overlap"), ("deficit_px", "deficit"))
    values = [f"{label} {float(measured[key]):.2f}".rstrip("0").rstrip(".") + " px"
              for key, label in fields if type(measured.get(key)) in (int, float)
              and math.isfinite(measured[key])]
    if values:
        fact = "; ".join(values[:3])
        if advice and len((advice + " (" + fact + ")").encode("utf-8")) <= 320:
            return advice + " (" + fact + ")"
        return fact
    return advice


def _story_action(finding):
    advice = _safe(finding.get("recommendation"), 240)
    locations = []
    for location in finding.get("locations", []):
        if not isinstance(location, str) or location.count("/") != 1:
            continue
        page, visual = location.split("/")
        if _safe(page, 80) and _safe(visual, 80):
            locations.append(f"{page}: {visual}")
        if len(locations) == 2:
            break
    if locations:
        text = (advice + " " if advice else "") + "See " + "; ".join(locations) + "."
        if len(text.encode("utf-8")) <= 360:
            return text
    return advice


def compact_feedback(evidence, digest):
    qa, story, repair = (evidence[k] for k in ("visual_qa", "story_triage", "spacing_repair"))
    plan = qa["spacing_repair_plan"]
    ops = plan["plan"]["operations"]
    measured_after = repair.get("after") if repair["status"] == "source_verified_candidate" else None
    current_audit = measured_after or qa["spacing_audit"]
    current_findings = (unify_findings(spacing_audit=measured_after)
                        if measured_after is not None else qa["unified_findings"])
    findings = sorted(current_findings["findings"], key=_rank)
    # Choose distinct defect families first, but retain all counts and the
    # full evidence; low-severity items never displace a higher-severity item.
    chosen = []
    for finding in findings:
        key = (finding["severity"], finding["category"], finding["subtype"])
        if key not in {r[0] for r in chosen}:
            chosen.append((key, finding))
    top = [{"page": _safe(f.get("page_id")), "visual": _safe(f.get("visual_id")),
            "issue": _safe(f["subtype"]), "severity": f["severity"],
            "basis": f["evidence_basis"], "action": _action(f)}
           for _, f in chosen[:3]]
    story_findings = [f for f in story.get("findings", [])
                      if str(f.get("check", "")).startswith("insight.")]
    story_top = [{"check": _safe(f["check"]), "status": f["status"],
                  "owner_decisions": f["decision_count"],
                   "action": _story_action(f)}
                 for f in story_findings[:2]]
    rendered = evidence.get("rendered_qa")
    rendered_findings = []
    rendered_status = "not_supplied"
    if rendered is not None:
        coverage = rendered["coverage"]
        if (isinstance(rendered.get("pixel_audit"), dict)
                and isinstance(rendered.get("intersection_audit"), dict)
                and coverage.get("bundle_evidence_mode") == "historical_bundle_only"):
            rendered_status = "existing_verified_source_bundle"
            rendered_findings = sorted(
                (f for f in rendered["unified_findings"]["findings"]
                 if any(source in ("pixel_quality", "intersection_audit")
                        for source in f["sources"])), key=_rank)
        else:
            rendered_status = "blocked"
    premium = evidence.get("premium", {})
    premium_top = [{"rule": _safe(f["rule"]), "page": _safe(f["page_id"]),
                    "importance": _safe(f["importance"]), "action": _safe(f["recommendation"], 240)}
                   for f in premium.get("top_three", [])[:2]]
    summary = {
        "schema": "vqs.design/1", "tool": "vqs.design", "source_sha256": qa["source_sha256"],
        "verdict": ("blocked" if repair["status"] in ("held", "repair_blocked")
                    else "pass"),
        "outcome": repair["status"],
        "authority": "source operation only; not report acceptance",
        "quality": {"subject": "candidate" if measured_after is not None else "original",
                    "source_sha256": current_audit["source_sha256"],
                    "source_status": current_audit["status"],
                    "finding_count": len(findings),
                    "severity_counts": dict(Counter(f["severity"] for f in findings)),
                    "raw_spacing_findings_before": qa["spacing_audit"]["finding_count"],
                    "raw_spacing_findings": current_audit["finding_count"],
                    "top": top, "omitted": len(findings)-len(top)},
        "story": {"subject": "original", "status": story["status"], "review_verdict": story.get("review_verdict"),
                  "insight_findings": len(story_findings), "top": story_top,
                  "owner_decisions": (story.get("summary") or {}).get("unresolved_decisions"),
                  "premium_subject": evidence.get("premium_subject", "original"),
                  "premium_findings": len(premium.get("findings", [])),
                  "premium_top": premium_top,
                  "omitted": len(story_findings)-len(story_top),
                  "premium_omitted": len(premium.get("findings", []))-len(premium_top)},
        "spacing": {"status": repair["status"], "proposed_operations": len(ops),
                    "held": len(plan["held"]),
                    "layout_findings_before": plan["verification"]["before_layout_finding_count"],
                    "predicted_after": plan["verification"]["after_layout_finding_count"],
                    "actual_layout_after": repair.get("actual_layout_after"),
                    "actual_total_spacing_after": repair.get("actual_total_spacing_after"),
                    "geometry_guard": repair.get("geometry_guard"),
                    "affected_page_count": len(plan["verification"]["affected_pages"]),
                    "affected_pages": [_safe(p) for p in plan["verification"]["affected_pages"][:8]],
                    "operations": [{"page": _safe(op["selector"]["page"]),
                                    "visual": _safe(op["selector"]["visual"]),
                                    "property": ("padding." + op["path"][5]
                                                 if op["type"] == "container.padding.set"
                                                 else "title.fontSize" if op["type"]=="typography.size"
                                                 else op["path"][-1]),
                                    "from": op["old"], "to": op["value"]}
                                   for op in ops[:3]], "omitted": max(0,len(ops)-3)},
        "rendered": {"status": rendered_status, "subject": "original",
                     "finding_count": len(rendered_findings),
                     "top": [{"page": _safe(f.get("page_id")), "visual": _safe(f.get("visual_id")),
                              "issue": _safe(f["subtype"]), "severity": f["severity"],
                              "action": _action(f)} for f in rendered_findings[:3]],
                     "omitted": max(0, len(rendered_findings)-3),
                     "current_candidate_rendered": False},
        "coverage": {"native_render": "not_run", "acceptance": "not_established",
                     "missing": sorted({b["stage"] for b in qa["coverage"]["mandatory_missing"]})},
        "details": {"file": "details.json", "sha256": digest,
                    "plan": repair.get("plan_file", "spacing-plan.json") if ops else None,
                    "plan_sha256": hashlib.sha256(_bytes(plan["plan"])).hexdigest() if ops else None,
                    "candidate": repair.get("candidate"),
                    "candidate_sha256": repair.get("candidate_sha256")},
        "next": {
            "no_spacing_edit_needed": "No measured spacing edit needed. Review remaining story, source fidelity and native evidence separately.",
            "proposed": "Review the proposed plan and materialize an isolated candidate before requesting affected-page renders.",
            "source_verified_candidate": "Render affected candidate pages; compare against existing baseline evidence, then address remaining findings. Review full owner options before story decisions.",
            "repair_blocked": "Inspect the local repair refusal. Do not review or promote an unverified candidate.",
            "held": "Review held findings and missing evidence before changing the source.",
        }[repair["status"]],
    }
    if plan["verification"].get("title_improvement_verified") and repair["status"] in (
            "proposed", "source_verified_candidate"):
        proof = plan["verification"]
        summary["next"] = (f"Peer-title inconsistencies {proof['title_finding_before']} to {proof['title_finding_after']} "
                           f"({'remeasured' if measured_after is not None else 'predicted'}); verify rendered title fit and hierarchy. "
                           + summary["next"])
    if plan["verification"].get("render_guided_trial_count") and repair["status"] in (
            "proposed", "source_verified_candidate"):
        summary["next"] = ("Bounded historical-pixel resize trial, not proven visual improvement. "
                           + summary["next"])
    # Hard byte budget (including newline); do not silently omit decisions or
    # evidence status. Full details are still available from the same run.
    while len(_bytes(summary))+1 > BUDGET:
        for section, key in (("spacing", "operations"), ("story", "premium_top"), ("quality", "top"), ("story", "top"), ("rendered", "top"), ("spacing", "affected_pages")):
            if summary[section][key]:
                summary[section][key].pop()
                if key != "affected_pages":
                    summary[section]["premium_omitted" if key == "premium_top" else "omitted"] += 1
                break
        else:
            raise ValueError("mandatory design feedback exceeds byte budget")
    return summary


def _geometry_fallback(built, response):
    """Retry once without the refused page's entire atomic formatting batch."""
    fallback = built.get("geometry_fallback")
    gate = response.get("metadata_gate")
    if (not isinstance(fallback, dict) or not isinstance(gate, dict)
            or gate.get("status") != "blocked" or response.get("run_id") is not None):
        return None
    ops = built["plan"]["operations"]
    index = gate.get("operation_index")
    n = fallback["operation_count"]
    if (type(index) is not int or not n <= index < len(ops)
            or ops[index]["type"] not in ("container.padding.set", "typography.size")):
        return None
    refused = ops[index]["selector"]["page"]
    deltas = fallback["page_deltas"]
    if refused not in deltas:
        return None
    kept = [op for op in ops[n:] if op["selector"]["page"] != refused]
    if not n and not kept:
        return None
    reduced = copy.deepcopy(built)
    remaining = copy.deepcopy(ops[:n] + kept)
    reduced["plan"]["operations"] = remaining
    reduced["plan"]["write_targets"] = sorted({w for op in remaining for w in op["writes"]})
    proof = copy.deepcopy(fallback["verification"])
    proof["after_layout_finding_count"] += sum(delta for page, delta in deltas.items()
                                               if page != refused)
    proof["no_edits_applied"] = False
    proof["net_improvement_verified"] = bool(proof["net_improvement_verified"]
                                            or any(op["type"]=="container.padding.set" for op in kept))
    title_deltas = fallback.get("title_page_deltas", {})
    if any(op["type"]=="typography.size" for op in kept):
        before = fallback["title_finding_before"]
        proof.update(title_finding_before=before,
                     title_finding_after=before+sum(delta for page,delta in title_deltas.items() if page!=refused),
                     title_improvement_verified=True)
    proof["advisory_edit_count"] += len(kept)
    proof["affected_pages"] = sorted({op["selector"]["page"] for op in remaining})
    proof["rendered_verification_status"] = "pending_affected_page_recapture"
    reduced["verification"] = proof
    start = fallback["edit_count"]
    reduced["edits"] = reduced["edits"][:start] + [
        edit for edit in reduced["edits"][start:] if edit["page"] != refused
    ]
    reduced.pop("geometry_fallback", None)
    reduced["held"].append({"page": refused,
                            "subtype": "padding_metadata" if ops[index]["type"]=="container.padding.set" else "typography_metadata",
                            "reason": "Microsoft metadata refused this page's atomic formatting batch"})
    return reduced


def probe(source, out, *, repair=False, backend="microsoft",
          bundle_dir=None, regions_dir=None, intent_contract=None):
    if not isinstance(repair, bool):
        raise TypeError("repair must be a boolean")
    if regions_dir is not None and bundle_dir is None:
        raise ValueError("regions require an existing verified bundle")
    report, model = _report_input(str(source), None)
    report = Path(report).resolve(strict=True)
    out = Path(out).absolute()
    protected = [report, report.parent] if Path(source).suffix.lower() == ".pbip" else [report]
    if model:
        protected.append(Path(model).resolve().parent)
    protected.extend(Path(p).resolve() for p in (bundle_dir, regions_dir) if p is not None)
    if (out.exists() or not out.parent.is_dir()
            or any(_has_link(p) for p in (out, *out.parents))
            or any(out.resolve().is_relative_to(p) for p in protected)):
        raise ValueError("use a new private output directory outside source/model")
    out.mkdir()
    sha = source_digest(report)
    rendered = None
    if bundle_dir is not None:
        # Only analyze the supplied evidence; no capture or provider call.
        rendered = run_visual_qa(report, bundle_dir=bundle_dir, regions_dir=regions_dir)
        if rendered["source_sha256"] != sha:
            raise ValueError("rendered analysis is not bound to the current source")
    premium = premium_audit(str(report), contract=intent_contract)
    premium_subject = "original"
    if premium["source_sha256"] != sha:
        raise ValueError("report changed during story preflight")
    built = build_design_plan(report, _rendered_qa=rendered, _intent_contract=intent_contract)
    # No capture planning, pixel crops, or specialist routing for source-only
    # design. The compact path must not execute unrelated engines.
    audit = built["audit"]
    qa = {"source_sha256": built["source_sha256"], "static_status": audit["status"],
          "spacing_audit": audit, "spacing_repair_plan": built,
          "unified_findings": unify_findings(spacing_audit=audit),
          "coverage": {"mandatory_missing": [{"stage": stage} for stage in
                       ("pixel_quality", "intersection_audit", "page_composition_review")]}}
    story = analyze(str(report), model, run_root=str(out/"runs"), run_id="story")
    if qa["source_sha256"] != sha or source_digest(report) != sha:
        raise ValueError("report changed during design probe")
    if story.get("source_sha256") != sha:
        # Unbound triage cannot become a story judgment.
        story = {"status": "blocked", "findings": [], "blocked_reasons": story.get("blocked_reasons", [])}
    built = qa["spacing_repair_plan"]
    if built["source_sha256"] != sha:
        raise ValueError("stale spacing plan")
    ops = built["plan"]["operations"]
    status = ("proposed" if ops and (built["verification"]["net_improvement_verified"]
                                     or built["verification"].get("title_improvement_verified")
                                     or built["verification"].get("render_guided_trial_count"))
              else "no_spacing_edit_needed" if built["verification"]["before_layout_finding_count"] == 0
                   and not built["held"] and audit["status"] != "unknown"
                   and all(p["status"] != "unknown" and not p.get("invalid_geometry_count")
                           for p in audit["pages"])
              else "held")
    applied = {"status": status}
    if ops:
        if status != "proposed":
            raise ValueError("unverified spacing proposal")
        plan_path = out/"spacing-plan.json"
        with plan_path.open("xb") as f:
            f.write(_bytes(built["plan"]))
        if repair:
            candidate = out/"candidate"/report.name
            candidate.parent.mkdir()
            if source_digest(report) != sha:
                raise ValueError("source changed before candidate repair")
            response = repair_candidate(str(plan_path), str(report), str(candidate),
                                        run_root=str(out/"runs"), run_id="spacing",
                                        authoring_backend=backend)
            refused_formatting = None
            refused_op_type = None
            if (response.get("verdict") == "blocked" and not candidate.exists()
                    and source_digest(report) == sha):
                reduced = _geometry_fallback(built, response)
                if reduced is not None:
                    refused_formatting = response
                    refused_op_type = ops[response["metadata_gate"]["operation_index"]]["type"]
                    built = reduced
                    ops = built["plan"]["operations"]
                    qa["spacing_repair_plan"] = built
                    plan_path = out/("partial-formatting-plan.json" if any(op["type"]=="typography.size" for op in ops)
                                     else "partial-padding-plan.json" if any(op["type"]=="container.padding.set" for op in ops)
                                     else "geometry-plan.json")
                    with plan_path.open("xb") as f:
                        f.write(_bytes(built["plan"]))
                    response = repair_candidate(str(plan_path), str(report), str(candidate),
                                                run_root=str(out/"runs"), run_id="spacing",
                                                authoring_backend=backend)
            applied = {"status": "repair_blocked", "repair_result": response,
                       "plan_file": plan_path.name}
            if refused_formatting is not None:
                applied["refused_formatting"] = refused_formatting
                # Preserve the old field only for an actual padding refusal.
                if refused_op_type == "container.padding.set":
                    applied["refused_padding"] = refused_formatting
                applied["original_proposal_file"] = "spacing-plan.json"
            if response["verdict"] == "pass":
                verified = verify_candidate(run_root=str(out/"runs"),run_id="spacing")
                applied["verification"] = verified
                if verified["verdict"] == "pass":
                    candidate_sha = source_digest(candidate)
                    guard = compare_candidate_layout(report, candidate, baseline_sha256=sha,
                        candidate_sha256=candidate_sha,
                        touched_pages={op["selector"]["page"] for op in ops})
                    after = audit_report_spacing(candidate)
                    actual_layout = sum(f["category"] in ("outer_layout", "internal_padding")
                                        for f in after["findings"])
                    applied.update(geometry_guard=guard["status"], guard=guard, after=after,
                                   actual_layout_after=actual_layout,
                                   actual_total_spacing_after=after["finding_count"])
                    title_ok = True
                    if built["verification"].get("title_improvement_verified"):
                        old_titles = _title_findings(audit["findings"])
                        new_titles = _title_findings(after["findings"])
                        title_ok = (len(new_titles)==built["verification"]["title_finding_after"]
                                    and _compare_layout_maps(_finding_map(old_titles), _finding_map(new_titles),
                                                             require_strict=True)[0])
                        applied.update(actual_title_after=len(new_titles),title_guard="pass" if title_ok else "fail")
                    if (title_ok and guard["status"] == "pass" and after["source_sha256"] == candidate_sha
                            and source_digest(candidate) == candidate_sha
                            and actual_layout == built["verification"]["after_layout_finding_count"]):
                        applied.update(status="source_verified_candidate",
                                       candidate=candidate.relative_to(out).as_posix(),
                                       candidate_sha256=candidate_sha)
                        # Story decisions remain pinned to the original; refresh
                        # only the cheap source design preflight on the candidate.
                        if intent_contract is None:
                            premium = premium_audit(str(candidate))
                            premium_subject = "candidate"
                            if premium["source_sha256"] != candidate_sha:
                                raise ValueError("candidate changed during design preflight")
                        # Never rebind an owner-supplied source contract to a
                        # different candidate implicitly.
    if source_digest(report) != sha:
        raise ValueError("original changed during design probe")
    evidence = {"visual_qa": qa, "story_triage": story, "premium": premium,
                "premium_subject": premium_subject, "rendered_qa": rendered, "spacing_repair": applied}
    # The full source audit is shared with the plan. Serialize it once.
    # A missing embedded copy is an explicit reference, not lost evidence.
    qa["spacing_repair_plan"] = {**built, "audit": None,
                                 "audit_ref": "visual_qa.spacing_audit"}
    raw = _bytes(evidence)
    with (out/"details.json").open("xb") as f:
        f.write(raw)
    return compact_feedback(evidence, hashlib.sha256(raw).hexdigest())


def run_design(source, out, *, propose=False, bundle_dir=None, regions_dir=None,
               intent_contract=None):
    """Stable-shaped draft entry point shared by CLI and MCP.

    Success means the requested source operation completed, not visual acceptance.
    """
    try:
        if not isinstance(propose, bool):
            raise TypeError("propose must be a boolean")
        return probe(source, out, repair=not propose, bundle_dir=bundle_dir,
                     regions_dir=regions_dir, intent_contract=intent_contract)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        # Never return machine paths, raw report text or arbitrary errors in the brief.
        return {"schema": "vqs.design/1", "tool": "vqs.design", "verdict": "blocked",
                "outcome": "blocked", "reason": type(exc).__name__,
                "next": "Use a readable report and a new private output directory; inspect local diagnostics.",
                "coverage": {"native_render": "not_run", "acceptance": "not_established"}}
