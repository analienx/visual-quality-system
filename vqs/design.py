"""Agent-facing source design and candidate repair. No implicit capture or promotion."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import time
from collections import Counter
from pathlib import Path

from vqs import stage_timer
from vqs.compact_result import _displayable
from vqs.evidence import decode_cache_scope, decode_cache_stats
from vqs.pbir import source_digest
from vqs.pipeline import repair_candidate, verify_candidate
from vqs.premium import audit as premium_audit
from vqs.repair.padding_repair import _title_findings, build_design_plan
from vqs.repair.rounds import MAX_ROUNDS, compose_scalar_plans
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
    top = []
    for _, f in chosen[:3]:
        page_id = _safe(f.get("page_id"))
        visual_id = _safe(f.get("visual_id"))
        item = {"page": page_id, "visual": visual_id,
                "issue": _safe(f["subtype"]), "severity": f["severity"],
                "basis": f["evidence_basis"], "action": _action(f)}
        if all(part and part not in (".", "..") and not any(c in part for c in "/\\:")
               for part in (page_id, visual_id)):
            item["file"] = f"definition/pages/{page_id}/visuals/{visual_id}/visual.json"
        top.append(item)
    story_findings = sorted(
        (f for f in story.get("findings", [])
         if str(f.get("check", "")).startswith("insight.")),
        key=lambda f: ({"fail": 0, "review": 1, "blocked": 2}.get(f.get("status"), 3),
                       -(f.get("decision_count") or 0), str(f.get("check", ""))),
    )
    story_top = [{"check": _safe(f["check"]), "status": f["status"],
                  "owner_decisions": f["decision_count"],
                   "action": _story_action(f)}
                 for f in story_findings[:2]]
    rendered = evidence.get("selected_rendered_qa") or evidence.get("rendered_qa")
    rendered_subject = "candidate" if evidence.get("selected_rendered_qa") else "original"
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
    premium_top = []
    seen_premium = set()
    for f in premium.get("top_three", []):
        key = (f.get("rule"), f.get("page_id"), f.get("visual_id"))
        if key in seen_premium:
            continue
        seen_premium.add(key)
        entry = {"rule": _safe(f["rule"]), "page": _safe(f["page_id"]),
                 "importance": _safe(f["importance"]), "action": _safe(f["recommendation"], 240)}
        vis = _safe(f.get("visual_id"))
        if vis:
            entry["visual"] = vis
        premium_top.append(entry)
        if len(premium_top) == 2:
            break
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
        "rendered": {"status": rendered_status, "subject": rendered_subject,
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
    if repair["status"] == "repair_blocked":
        # Say why, not only that: the reason is already sealed in details.json.
        reasons = (repair.get("repair_result") or {}).get("blocked_reasons") or []
        reason = _safe(str(reasons[0]), 300) if reasons else None
        if reason:
            summary["next"] = f"Repair blocked: {reason}. " + summary["next"]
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
    convergence = repair.get("convergence")
    if convergence and repair["status"]=="source_verified_candidate":
        summary["next"] = (f"Source repair passes: {convergence['accepted_rounds']}; "
                           f"stop: {convergence['stop_reason']}. " + summary["next"])
    runtime = repair.get("render_loop")
    if runtime:
        opened = sorted({a["opened_pid"] for a in runtime.get("attempts",[])
                         if type(a.get("opened_pid")) is int})
        selected = runtime.get("selected_subject") == "candidate"
        summary["rendered"]["current_candidate_rendered"] = selected
        spacing = [i for i in runtime.get("rendered_spacing", []) if isinstance(i, dict)]
        if spacing:
            # Most actionable first: contact, ineffective padding, then margins.
            order = ["edge_contact", "table_capacity_overflow", "table_horizontal_overflow",
                     "renderer_padding_not_effective", "padding_tight", "table_capacity_advisory",
                     "title_body_gap", "plot_area_margin", "renderer_or_content_margin"]
            spacing.sort(key=lambda i: order.index(i["cls"]) if i.get("cls") in order else len(order))
            summary["rendered"]["spacing"] = [
                {"page": _safe(i.get("page")), "visual": _safe(i.get("visual")), "side": _safe(i.get("side")),
                 "px": i.get("px"), "class": _safe(i.get("cls")), "action": _safe(i.get("action"))}
                for i in spacing[:3]]
            summary["rendered"]["spacing_omitted"] = len(spacing) - 3 if len(spacing) > 3 else 0
        summary["coverage"]["native_render"] = (
            "compared" if runtime.get("attempts") and any(a.get("comparison") for a in runtime["attempts"])
            else "baseline_only" if runtime.get("baseline_ready") else "blocked")
        scoped = runtime.get("scoped_review", {})
        recommendation = scoped.get("pixel_recommendation")
        if recommendation:
            # Compact machine-readable guidance; never a release verdict.
            summary["rendered"]["scoped_recommendation"] = recommendation["action"]
        if selected:
            summary["next"] = ("Render comparison prefers the selected candidate for review; "
                               f"{runtime['stop_reason']}. Inspect local comparison evidence and owner options. "
                               "Full answer/interaction acceptance remains unproven.")
        elif runtime.get("status")=="review_only":
            summary["verdict"]="blocked"
            obs=runtime["scoped_review"]
            summary["rendered"]["current_candidate_rendered"]=True
            summary["coverage"]["native_render"]="compared_review_only"
            summary["next"]=(f"Candidate captured; {obs['observed_questions']}/{obs['unique_questions']} "
                             f"independent answers match, {obs['unsupported_visuals']} unsupported visual(s). "
                             f"Observed defects: {obs['cleared']} cleared, {obs['reduced']} reduced, "
                             f"{obs['new']} new, {obs['worsened']} worsened; "
                             f"{obs['unexplained_pages']} unexplained page(s), {obs['unmeasured_visuals']} unmeasured visual(s). "
                             f"{obs['observed_pages']} page(s) compared; {obs['unobserved_pages']} not compared. "
                             "Inspect local candidate comparison; visual-state parity unproven. No automatic retry or promotion.")
            if obs.get("pixel_recommendation"):
                summary["next"] = ("Observed-pixel recommendation: "
                                   + obs["pixel_recommendation"]["reason"] + ". "
                                   + summary["next"])
        elif runtime.get("status") == "blocked" or runtime.get("attempts"):
            summary["verdict"] = "blocked"
            summary["next"] = (f"Rendered loop stopped: {runtime['stop_reason']}. "
                               "No rendered winner established; inspect local evidence. Original preserved.")
            if runtime.get("scoped_review"):
                obs=runtime["scoped_review"]
                summary["coverage"]["native_render"]="compared_review_only"
                summary["next"] += (" Observed-pixel recommendation: "
                                    + obs["pixel_recommendation"]["reason"]
                                    + ". Visual-state parity unproven; rejected candidate remains private.")
            if repair["status"]=="source_verified_candidate":
                summary["next"] += " Source-verified candidate retained; native comparison not established."
            if runtime["stop_reason"] in ("snapshot_budget_exceeded","snapshot_storage_mode_unsupported"):
                summary["next"] += " Use source repair evidence and host review; do not retry the same snapshot."
        # Selected partial observations are useful for repair guidance, not
        # evidence that unobserved pages were rendered or preserved.
        observed = next((a["affected_page_observation"] for a in reversed(runtime.get("attempts", []))
                         if a.get("affected_page_observation")
                         and (not selected or a.get("candidate_sha256") == repair.get("candidate_sha256"))), None)
        if observed is not None:
            summary["coverage"]["native_render"] = "compared_review_only"
            summary["rendered"]["observed_pages"] = len(observed["observed_pages"])
            summary["rendered"]["unobserved_pages"] = len(observed["unobserved_pages"])
            summary["rendered"]["full_report_equivalence"] = "unproven"
        if opened:
            summary["next"] += (" Run-opened Desktop PID(s) " + ", ".join(map(str,opened))
                                + " left open for owner review/closure.")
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


def _materialize_round(report, sha, built, audit, out, backend, number=1):
    """Replay a cumulative plan from the immutable original; never promote."""
    ops = built["plan"]["operations"]
    run_id = "spacing" if number == 1 else f"spacing-{number}"
    plan_path = out/("spacing-plan.json" if number == 1 else f"spacing-plan-round{number}.json")
    with plan_path.open("xb") as f:
        f.write(_bytes(built["plan"]))
    candidate = out/("candidate" if number == 1 else f"candidate-round{number}")/report.name
    candidate.parent.mkdir()
    if source_digest(report) != sha:
        raise ValueError("source changed before candidate repair")
    response = repair_candidate(str(plan_path), str(report), str(candidate),
                                run_root=str(out/"runs"), run_id=run_id,
                                authoring_backend=backend)
    refused_formatting = None
    refused_op_type = None
    if (number == 1 and response.get("verdict") == "blocked" and not candidate.exists()
            and source_digest(report) == sha):
        reduced = _geometry_fallback(built, response)
        if reduced is not None:
            refused_formatting = response
            refused_op_type = ops[response["metadata_gate"]["operation_index"]]["type"]
            built = reduced
            ops = built["plan"]["operations"]
            plan_path = out/("partial-formatting-plan.json" if any(op["type"]=="typography.size" for op in ops)
                             else "partial-padding-plan.json" if any(op["type"]=="container.padding.set" for op in ops)
                             else "geometry-plan.json")
            with plan_path.open("xb") as f:
                f.write(_bytes(built["plan"]))
            response = repair_candidate(str(plan_path), str(report), str(candidate),
                                        run_root=str(out/"runs"), run_id=run_id,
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
        verified = verify_candidate(run_root=str(out/"runs"),run_id=run_id)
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
            # Actual source improvement must survive replay, including
            # magnitude, not just the predicted count. A source-neutral
            # historical-pixel trial is explicitly allowed to await render.
            proof = built["verification"]
            trial_only = (proof.get("render_guided_trial_count")
                          and not proof["net_improvement_verified"]
                          and not proof.get("title_improvement_verified"))
            progress, reason = _source_progress(audit, after, require_complete=False,
                                                require_strict=not trial_only)
            applied["source_progress_guard"] = {"status":"pass" if progress else "fail",
                                                "reason":reason}
            if (progress and title_ok and guard["status"] == "pass" and after["source_sha256"] == candidate_sha
                    and source_digest(candidate) == candidate_sha
                    and actual_layout == built["verification"]["after_layout_finding_count"]):
                applied.update(status="source_verified_candidate",
                               candidate=candidate.relative_to(out).as_posix(),
                               candidate_sha256=candidate_sha)
    return built, applied


def _repair_finding_map(audit):
    return _finding_map([f for f in audit["findings"]
                         if f["category"] in ("outer_layout", "internal_padding")
                         or f.get("subtype") == "inconsistent_title_font_size"])


def _source_progress(before, after, *, require_complete=True, require_strict=True):
    """Pareto comparison; no trade of new regressions for a lower count."""
    def unknown(audit):
        return {p["page_id"]:p.get("invalid_geometry_count",0)
                for p in audit["pages"]
                if p["status"]=="unknown" or p.get("invalid_geometry_count")}
    old_unknown, new_unknown = unknown(before), unknown(after)
    if (before["fidelity_coverage"] != after["fidelity_coverage"]
            or old_unknown != new_unknown
            or (require_complete and (old_unknown or before["status"]=="unknown"
                                      or after["status"]=="unknown"))):
        return False, "incomplete_or_changed_source_coverage"
    if not _compare_layout_maps(_finding_map(before["findings"]),
                                _finding_map(after["findings"]))[0]:
        return False, "source_regression"
    if not _compare_layout_maps(_repair_finding_map(before),
                                _repair_finding_map(after), require_strict=require_strict)[0]:
        return False, "no_measured_progress"
    return True, None


def _plan_key(plan):
    return hashlib.sha256(_bytes(sorted(
        [(op["selector"]["page"], op["selector"]["visual"], op["path"], op["old"], op["value"])
         for op in plan["operations"]], key=lambda x: (x[0],x[1],str(x[2]))))).hexdigest()


def _cumulative_plan(best, extension):
    result = copy.deepcopy(best)
    plan = compose_scalar_plans(best["plan"], extension["plan"])
    result["plan"] = plan
    result["held"] = extension["held"]
    result.pop("geometry_fallback", None)
    ops = plan["operations"]
    proof = result["verification"]
    next_proof = extension["verification"]
    proof.update(after_layout_finding_count=next_proof["after_layout_finding_count"],
                 net_improvement_verified=bool(proof["net_improvement_verified"]
                                              or next_proof["net_improvement_verified"]),
                 affected_pages=sorted({op["selector"]["page"] for op in ops}),
                 advisory_edit_count=sum(op.get("basis")!="policy_mandated" for op in ops),
                 policy_mandated_edit_count=sum(op.get("basis")=="policy_mandated" for op in ops),
                 no_edits_applied=not ops)
    if any(op["type"]=="typography.size" for op in ops):
        initial_titles = len(_title_findings(result["audit"]["findings"]))
        final_titles = next_proof.get("title_finding_after",len(_title_findings(extension["audit"]["findings"])))
        proof.update(title_finding_before=initial_titles,title_finding_after=final_titles,
                     title_improvement_verified=final_titles<initial_titles)
    if next_proof.get("render_guided_trial_count"):
        proof["render_guided_trial_count"] = (proof.get("render_guided_trial_count",0)
                                               + next_proof["render_guided_trial_count"])
        result["render_guided_trials"] = (result.get("render_guided_trials",[])
                                           + extension.get("render_guided_trials",[]))
    result["edits"] = [{"op":op["type"],"page":op["selector"]["page"],
                        "visual":op["selector"]["visual"],"path":op["path"],
                        "old":op["old"],"new":op["value"],"basis":op.get("basis","advisory"),
                        "reason":op["reason"]} for op in ops]
    return result


def _converge(report, sha, audit, best, applied, out, backend, *, intent_contract):
    """Bounded monotonic repair search, retaining the last proven candidate.

    Replan only against a verified candidate. Each replay must pass the
    original-bound pipeline AND improve upon the last accepted state.
    No screenshots, provider calls, semantic changes or owner rebindings.
    """
    records = [{"round":1,"status":applied["status"],"plan":applied.get("plan_file"),
                "candidate_sha256":applied.get("candidate_sha256")}]
    accepted = int(applied["status"] == "source_verified_candidate")
    reason = "initial_repair_blocked"
    seen_plans = {_plan_key(best["plan"])}
    seen_sources = {sha, applied.get("candidate_sha256")}
    if accepted:
        if best["verification"].get("render_guided_trial_count"):
            reason = "render_required"
        elif intent_contract is not None:
            reason = "owner_intent_bound"
        elif applied.get("refused_formatting"):
            reason = "metadata_refusal"
        else:
            for number in range(2, MAX_ROUNDS+1):
                previous = out/applied["candidate"]
                previous_sha = applied["candidate_sha256"]
                previous_audit = applied["after"]
                if source_digest(report)!=sha or source_digest(previous)!=previous_sha:
                    raise ValueError("accepted source changed during convergence")
                if not _repair_finding_map(previous_audit):
                    reason = "no_supported_findings"
                    break
                try:
                    extension = build_design_plan(previous)
                    if extension["source_sha256"] != previous_sha:
                        raise ValueError("stale continuation plan")
                    if not extension["plan"]["operations"]:
                        # Held findings now describe the selected candidate,
                        # rather than defects superseded by earlier rounds.
                        best["held"] = extension["held"]
                        reason = "no_supported_repairs"
                        break
                    if not (extension["verification"]["net_improvement_verified"]
                            or extension["verification"].get("title_improvement_verified")):
                        reason = "no_predicted_progress"
                        break
                    proposal = _cumulative_plan(best,extension)
                    key = _plan_key(proposal["plan"])
                    if not proposal["plan"]["operations"] or key in seen_plans:
                        reason = "repeated_plan"
                        break
                    seen_plans.add(key)
                    candidate_plan, attempt = _materialize_round(
                        report,sha,proposal,audit,out,backend,number)
                except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
                    records.append({"round":number,"status":"blocked","reason":type(exc).__name__})
                    reason = "continuation_blocked"
                    break
                record = {"round":number,"status":attempt["status"],
                          "plan":attempt.get("plan_file"),
                          "candidate_sha256":attempt.get("candidate_sha256")}
                records.append(record)
                if attempt["status"]!="source_verified_candidate":
                    record["evidence"] = attempt
                    reason = "continuation_blocked"
                    break
                if attempt["candidate_sha256"] in seen_sources:
                    reason = "repeated_source"
                    record["status"] = "rejected"
                    break
                improved, why = _source_progress(previous_audit,attempt["after"])
                if improved:
                    # Cumulative safeguards prevent slow erosion of original
                    # hierarchy and verify the actual transition, not just totals.
                    transition = compare_candidate_layout(
                        previous,out/attempt["candidate"],baseline_sha256=previous_sha,
                        candidate_sha256=attempt["candidate_sha256"],
                        touched_pages=set(extension["verification"]["affected_pages"]))
                    improved = transition["status"]=="pass"
                    why = None if improved else "transition_geometry_regression"
                    record["transition_guard"] = transition
                if not improved:
                    reason = why
                    record.update(status="rejected",reason=why,evidence=attempt)
                    break
                seen_sources.add(attempt["candidate_sha256"])
                best,applied = candidate_plan,attempt
                accepted += 1
                reason = "round_limit"
    if accepted and (source_digest(report)!=sha
                     or source_digest(out/applied["candidate"])!=applied["candidate_sha256"]):
        raise ValueError("accepted source changed during convergence")
    applied["convergence"] = {"accepted_rounds":accepted,"stop_reason":reason,
                              "attempts":records,"max_rounds":MAX_ROUNDS}
    return best,applied


def _render_converge(report, sha, audit, built, applied, out, backend, session, intent_contract):
    """Render only source-verified candidates. Keep the last review-preferred one.

    Source convergence already happened without intermediate captures. At most
    one additional evidence-guided proposal is materialized and rendered.
    """
    from vqs.design_runtime import MAX_RENDER_CANDIDATES

    runtime = {"baseline_ready":True, "status":"blocked", "selected_subject":"original",
               "attempts":session.attempts, "stop_reason":"no_verified_candidate"}
    if applied["status"]!="source_verified_candidate":
        runtime.update(status="completed" if applied["status"]=="no_spacing_edit_needed" else "blocked",
                       stop_reason=applied["status"])
        applied["render_loop"]=runtime
        return built,applied,None
    first = session.compare(out/applied["candidate"],applied["candidate_sha256"],
                            source_improved=_source_progress(audit,applied["after"])[0],
                            targets=(built.get("render_guided_trials") or []
                                     if built["verification"].get("render_guided_trial_count") else None))
    action=first["decision"]["action"]
    if action=="review_scoped_candidate":
        # Keep the actual source-verified candidate accessible to the host
        # along with observed pixels. No automated continuation or winner.
        runtime.update(status="review_only",stop_reason=action,
                       observed_subject="candidate",scoped_review=first["scoped_review"])
        applied["render_loop"]=runtime
        return built,applied,None
    if action!="prefer_candidate_for_review":
        # Retain the source candidate and sealed plan only as private
        # attempt evidence; do not return it as the rendered winner.
        runtime.update(stop_reason=action,source_candidate=applied)
        if first.get("scoped_review"):
            runtime["scoped_review"]=first["scoped_review"]
        return built,{"status":"repair_blocked","plan_file":applied["plan_file"],
                      "render_loop":runtime},None
    runtime.update(status="review_preferred",selected_subject="candidate",stop_reason="render_budget")
    selected_qa=None
    if intent_contract is not None:
        runtime["stop_reason"]="owner_intent_bound"
    elif applied.get("refused_formatting"):
        runtime["stop_reason"]="metadata_refusal"
    else:
        try:
            # Analyze existing candidate pixels, never take another screenshot
            # just to decide whether there is a feasible residual repair.
            previous=out/applied["candidate"]
            previous_sha=applied["candidate_sha256"]
            is_partial_obs=(session.bundle is not None
                            and (session.bundle/"design-observation.json").is_file())
            if not is_partial_obs:
                selected_qa=run_visual_qa(previous,bundle_dir=session.bundle)
                if selected_qa["source_sha256"]!=previous_sha:
                    raise ValueError("selected rendered QA is stale")
            spacing=None
            if is_partial_obs and first.get("candidate_sha256")==previous_sha:
                # The selected candidate's own affected-page pixels; no new capture.
                spacing={"source_sha256":previous_sha,"scale":session.scale,
                         "observation_sha256":first.get("observation_sha256"),
                         "observations":first["comparison_details"].get("observations"),
                         "operations":built["plan"]["operations"]}
            with stage_timer.stage("repair_planning"):
                extension=build_design_plan(previous,_rendered_qa=selected_qa,_rendered_spacing=spacing)
            if extension.get("rendered_spacing"):
                runtime["rendered_spacing"]=extension["rendered_spacing"][:24]
            proof=extension["verification"]
            if extension["source_sha256"]!=previous_sha:
                raise ValueError("selected continuation plan is stale")
            if not extension["plan"]["operations"] or not (
                    proof["net_improvement_verified"] or proof.get("title_improvement_verified")
                    or proof.get("render_guided_trial_count")):
                runtime["stop_reason"]="no_supported_residual_repair"
            else:
                proposal=_cumulative_plan(built,extension)
                if (not proposal["plan"]["operations"]
                        or _plan_key(proposal["plan"])==_plan_key(built["plan"])):
                    runtime["stop_reason"]="repeated_plan"
                else:
                    # Use a unique replay path beyond the source-only rounds.
                    with stage_timer.stage("authoring_and_source_verification"):
                        later,attempt=_materialize_round(report,sha,proposal,audit,out,backend,MAX_ROUNDS+1)
                    runtime["continuation_source"]=copy.deepcopy(attempt)
                    if attempt["status"]!="source_verified_candidate":
                        runtime["stop_reason"]="continuation_source_blocked"
                    elif attempt["candidate_sha256"] in {sha,previous_sha}:
                        runtime["stop_reason"]="repeated_source"
                    else:
                        ok,_=_source_progress(applied["after"],attempt["after"],
                                              require_strict=not proof.get("render_guided_trial_count"))
                        if ok:
                            guard=compare_candidate_layout(previous,out/attempt["candidate"],
                                baseline_sha256=previous_sha,candidate_sha256=attempt["candidate_sha256"],
                                touched_pages=set(proof["affected_pages"]))
                            runtime["continuation_geometry_guard"]=guard
                            ok=guard["status"]=="pass"
                        if not ok:
                            runtime["stop_reason"]="continuation_source_regression"
                        elif len(session.attempts)<MAX_RENDER_CANDIDATES:
                            trials=extension.get("render_guided_trials") or []
                            observed=session.compare(out/attempt["candidate"],attempt["candidate_sha256"],
                                source_improved=_source_progress(applied["after"],attempt["after"])[0],
                                targets=trials if proof.get("render_guided_trial_count") else None)
                            runtime["stop_reason"]=observed["decision"]["action"]
                            if runtime["stop_reason"]=="prefer_candidate_for_review":
                                # The final cumulative plan is original-bound.
                                # Preserve prior source pass evidence separately.
                                attempt["convergence"]=applied.get("convergence")
                                built,applied=later,attempt
                                selected_qa=None
                                runtime["stop_reason"]="render_budget"
        except (OSError,ValueError,TypeError,KeyError,LookupError,RuntimeError) as exc:
            runtime["stop_reason"]="continuation_blocked"
            runtime["error"]={"type":type(exc).__name__,"detail":str(exc)}
    if selected_qa is not None and selected_qa.get("source_sha256") != applied["candidate_sha256"]:
        selected_qa=None
    if selected_qa is None and not (session.bundle is not None
                                    and (session.bundle/"design-observation.json").is_file()):
        try:
            current=run_visual_qa(out/applied["candidate"],bundle_dir=session.bundle)
            if current["source_sha256"]==applied["candidate_sha256"]:
                selected_qa=current
        except (OSError,ValueError,TypeError,KeyError,LookupError,RuntimeError) as exc:
            runtime["final_qa_error"]={"type":type(exc).__name__,"detail":str(exc)}
    if (source_digest(report)!=sha or source_digest(out/applied["candidate"])!=applied["candidate_sha256"]):
        raise ValueError("selected rendered candidate changed")
    runtime["selected_bundle"]=session.bundle.relative_to(out).as_posix()
    runtime["selected_bundle_sha256"]=session.bundle_sha
    applied["render_loop"]=runtime
    return built,applied,selected_qa


def _run_metrics(out, session, started):
    """Diagnostic cost record; never evidence or authority."""
    totals = {"bridge_screenshot_requests": 0, "semantic_queries": 0}
    files = sorted(out.rglob("capture-work.json"))
    for path in files:
        try:
            work = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            work = None
        for key, total in totals.items():
            value = work.get(key) if isinstance(work, dict) else None
            # Missing, malformed or unrecorded counts are unknown, never zero.
            totals[key] = total + value if type(total) is int and type(value) is int else None
    if not files:
        totals = dict.fromkeys(totals)
    ws = session.workspace_summary() if session is not None else None
    return {"authority": "diagnostic_only",
            "wall_seconds": round(time.monotonic() - started, 3),
            "desktop_launches": ws["desktop_launches"] if ws else 0,
            "reloads": ws["reloads"] if ws else 0,
            "reload_seconds": ws["reload_seconds"] if ws else [],
            "screenshots": totals["bridge_screenshot_requests"],
            "semantic_queries": totals["semantic_queries"],
            # Diagnostic, overlapping (see vqs.stage_timer); never evidence.
            "stage_seconds": stage_timer.seconds(),
            "png_cache": decode_cache_stats()}


def probe(source, out, *, repair=False, backend="microsoft",
          bundle_dir=None, regions_dir=None, intent_contract=None, desktop=False):
    """One design run; its decoded-frame cache lives and dies with it."""
    with decode_cache_scope():
        return _probe(source, out, repair=repair, backend=backend, bundle_dir=bundle_dir,
                      regions_dir=regions_dir, intent_contract=intent_contract, desktop=desktop)


def _probe(source, out, *, repair, backend, bundle_dir, regions_dir, intent_contract, desktop):
    if not isinstance(repair, bool) or not isinstance(desktop,bool):
        raise TypeError("repair and desktop must be booleans")
    started = time.monotonic()
    stage_timer.reset()
    if desktop and not repair:
        raise ValueError("Desktop design requires explicit candidate repair mode")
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
    session = None
    runtime_error = None
    selected_rendered_qa = None
    def prepare_render_session(candidate=None,candidate_sha=None):
        nonlocal session, bundle_dir, runtime_error, rendered
        from vqs.design_runtime import RenderSession

        session=RenderSession(report,sha,out,baseline_bundle=bundle_dir)
        try:
            with stage_timer.stage("render_session_prepare"):
                bundle_dir=session.prepare(candidate=candidate,candidate_sha=candidate_sha)
            if bundle_dir is not None and rendered is None and not (Path(bundle_dir)/"design-observation.json").is_file():
                rendered=run_visual_qa(report,bundle_dir=bundle_dir,regions_dir=regions_dir)
                if rendered["source_sha256"]!=sha:
                    raise ValueError("baseline QA is stale")
        except (OSError,ValueError,TypeError,KeyError,LookupError,RuntimeError) as exc:
            from vqs.powerbi.snapshot import SnapshotLimitError, SnapshotUnsupportedError
            runtime_error={"type":type(exc).__name__,"detail":str(exc),
                           "reason":"snapshot_budget_exceeded" if isinstance(exc,SnapshotLimitError)
                           else "snapshot_storage_mode_unsupported" if isinstance(exc,SnapshotUnsupportedError)
                           else "baseline_unavailable"}
            session=None

    if bundle_dir is not None:
        # Only analyze the supplied evidence; no capture or provider call.
        rendered = run_visual_qa(report, bundle_dir=bundle_dir, regions_dir=regions_dir)
        if rendered["source_sha256"] != sha:
            raise ValueError("rendered analysis is not bound to the current source")
    premium = premium_audit(str(report), contract=intent_contract)
    premium_subject = "original"
    if premium["source_sha256"] != sha:
        raise ValueError("report changed during story preflight")
    with stage_timer.stage("source_audit_and_plan"):
        built = build_design_plan(report, _rendered_qa=rendered, _intent_contract=intent_contract)
    if desktop and not built["plan"]["operations"] and bundle_dir is None:
        # A render-only trial is legitimate even with clean source spacing.
        # But do not capture merely for an unsupported visual type, an
        # empty canvas or an owner/story-only blocker. Check native targets
        # using the same exclusions as the rendered trial planner.
        from vqs.repair.padding_repair import _render_trial_targets
        if _render_trial_targets(report):
            prepare_render_session()
            if rendered is not None and session is not None:
                built=build_design_plan(report,_rendered_qa=rendered,_intent_contract=intent_contract)
    # No capture planning, pixel crops, or specialist routing for source-only
    # design. The compact path must not execute unrelated engines.
    audit = built["audit"]
    qa = {"source_sha256": built["source_sha256"], "static_status": audit["status"],
          "spacing_audit": audit, "spacing_repair_plan": built,
          "unified_findings": unify_findings(spacing_audit=audit),
          "coverage": {"mandatory_missing": [{"stage": stage} for stage in
                       ("pixel_quality", "intersection_audit", "page_composition_review")]}}
    with stage_timer.stage("story_triage"):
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
        if repair:
            with stage_timer.stage("authoring_and_source_verification"):
                built, applied = _materialize_round(report,sha,built,audit,out,backend)
                built, applied = _converge(report,sha,audit,built,applied,out,backend,
                                           intent_contract=intent_contract)
            if desktop and session is None and runtime_error is None and applied["status"]=="source_verified_candidate":
                # Defer the expensive original snapshot and screenshots
                # until source authoring has actually produced a candidate.
                prepare_render_session(out/applied["candidate"],applied["candidate_sha256"])
            if session is not None:
                built,applied,selected_rendered_qa=_render_converge(
                    report,sha,audit,built,applied,out,backend,session,intent_contract)
                applied["render_loop"]["workspace"]=session.workspace_summary()
            qa["spacing_repair_plan"] = built
            if applied["status"]=="source_verified_candidate" and intent_contract is None:
                candidate = out/applied["candidate"]
                premium = premium_audit(str(candidate))
                premium_subject = "candidate"
                if premium["source_sha256"] != applied["candidate_sha256"]:
                    raise ValueError("candidate changed during design preflight")
        else:
            with (out/"spacing-plan.json").open("xb") as f:
                f.write(_bytes(built["plan"]))
    if desktop and "render_loop" not in applied:
        applied["render_loop"]={"status":"blocked" if runtime_error else "completed",
                                "baseline_ready":session is not None,"selected_subject":"original",
                                 "attempts":[],"stop_reason":runtime_error["reason"] if runtime_error else
                                "no_supported_render_targets" if session is None and not ops else applied["status"],
                                "error":runtime_error}
    if source_digest(report) != sha:
        raise ValueError("original changed during design probe")
    if (applied["status"]=="source_verified_candidate"
            and source_digest(out/applied["candidate"])!=applied["candidate_sha256"]):
        raise ValueError("selected candidate changed before final evidence")
    evidence = {"visual_qa": qa, "story_triage": story, "premium": premium,
                "premium_subject": premium_subject, "rendered_qa": rendered,
                "selected_rendered_qa":selected_rendered_qa,"spacing_repair": applied,
                "metrics": _run_metrics(out, session, started)}
    # The full source audit is shared with the plan. Serialize it once.
    # A missing embedded copy is an explicit reference, not lost evidence.
    qa["spacing_repair_plan"] = {**built, "audit": None,
                                 "audit_ref": "visual_qa.spacing_audit"}
    raw = _bytes(evidence)
    with (out/"details.json").open("xb") as f:
        f.write(raw)
    return compact_feedback(evidence, hashlib.sha256(raw).hexdigest())


def run_design(source, out, *, propose=False, bundle_dir=None, regions_dir=None,
               intent_contract=None, desktop=False):
    """Stable-shaped draft entry point shared by CLI and MCP.

    Success means the requested source operation completed, not visual acceptance.
    """
    try:
        if not isinstance(propose, bool):
            raise TypeError("propose must be a boolean")
        return probe(source, out, repair=not propose, bundle_dir=bundle_dir,
                     regions_dir=regions_dir, intent_contract=intent_contract,desktop=desktop)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        # Never return machine paths, raw report text or arbitrary errors in the brief.
        return {"schema": "vqs.design/1", "tool": "vqs.design", "verdict": "blocked",
                "outcome": "blocked", "reason": type(exc).__name__,
                "next": "Use a readable report and a new private output directory; inspect local diagnostics.",
                "coverage": {"native_render": "not_run", "acceptance": "not_established"}}
