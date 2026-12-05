"""Contributor-only design workflow experiment; not a public CLI/MCP contract.

Uses existing engines. No live capture, separate AI provider or promotion.
All details stay in a new private directory. --repair is for disposable
fixture candidates; native review remains pending.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vqs.compact_result import _displayable
from vqs.pbir import source_digest
from vqs.pipeline import repair_candidate, verify_candidate
from vqs.repair.spacing_repair import compare_candidate_layout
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
            priority, str(f.get("finding_key")))


def _action(finding):
    fallback = {
        "title_format_unit_mismatch": "Check the declared title unit against the bound measure format; preserve business meaning.",
        "zero_framed_padding": "Inspect the framed visual's title, labels and content spacing in a current render.",
        "peer_size_inconsistency": "Match comparable peer sizes only where content space and hierarchy are preserved.",
        "edge_alignment_drift": "Align comparable peers to a coherent existing edge; verify adjacent visuals.",
    }
    return _safe(finding.get("remediation_hint"), 240) or fallback.get(finding.get("subtype"))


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
                  "action": _safe(f.get("recommendation"), 240)}
                 for f in story_findings[:2]]
    summary = {
        "prototype": True, "source_sha256": qa["source_sha256"],
        "quality": {"subject": "candidate" if measured_after is not None else "original",
                    "source_status": current_audit["status"],
                    "finding_count": len(findings),
                    "severity_counts": dict(Counter(f["severity"] for f in findings)),
                    "raw_spacing_findings_before": qa["spacing_audit"]["finding_count"],
                    "raw_spacing_findings": current_audit["finding_count"],
                    "top": top, "omitted": len(findings)-len(top)},
        "story": {"status": story["status"], "review_verdict": story.get("review_verdict"),
                  "insight_findings": len(story_findings), "top": story_top,
                  "owner_decisions": (story.get("summary") or {}).get("unresolved_decisions"),
                  "omitted": len(story_findings)-len(story_top)},
        "spacing": {"status": repair["status"], "proposed_operations": len(ops),
                    "held": len(plan["held"]),
                    "layout_findings_before": plan["verification"]["before_layout_finding_count"],
                    "predicted_after": plan["verification"]["after_layout_finding_count"],
                    "actual_layout_after": repair.get("actual_layout_after"),
                    "actual_total_spacing_after": repair.get("actual_total_spacing_after"),
                    "geometry_guard": repair.get("geometry_guard"),
                    "operations": [{"page": _safe(op["selector"]["page"]),
                                    "visual": _safe(op["selector"]["visual"]),
                                    "property": op["path"][-1], "from": op["old"], "to": op["value"]}
                                   for op in ops[:3]], "omitted": max(0,len(ops)-3)},
        "coverage": {"native_render": "not_run", "acceptance": "not_established",
                     "missing": sorted({b["stage"] for b in qa["coverage"]["mandatory_missing"]})},
        "details": {"file": "details.json", "sha256": digest,
                    "plan": "spacing-plan.json" if ops else None,
                    "plan_sha256": hashlib.sha256(_bytes(plan["plan"])).hexdigest() if ops else None,
                    "candidate": repair.get("candidate")},
        "next": ("No spacing edit needed. Native and story evidence remain separate."
                 if repair["status"] == "no_spacing_edit_needed" else
                 "Inspect the affected pages in Desktop; review remaining findings and full owner options. Never promote from this probe."),
    }
    # Hard byte budget (including newline); do not silently omit decisions or
    # evidence status. Full details are still available from the same run.
    while len(_bytes(summary))+1 > BUDGET:
        for section, key in (("spacing", "operations"), ("quality", "top"), ("story", "top")):
            if summary[section][key]:
                summary[section][key].pop()
                summary[section]["omitted"] += 1
                break
        else:
            raise ValueError("mandatory design feedback exceeds byte budget")
    return summary


def probe(source, out, *, repair=False, backend="microsoft"):
    report, model = _report_input(str(source), None)
    report = Path(report).resolve(strict=True)
    out = Path(out).absolute()
    protected = [report, report.parent] if Path(source).suffix.lower() == ".pbip" else [report]
    if model:
        protected.append(Path(model).resolve().parent)
    if (out.exists() or not out.parent.is_dir()
            or any(_has_link(p) for p in (out, *out.parents))
            or any(out.resolve().is_relative_to(p) for p in protected)):
        raise ValueError("use a new private output directory outside source/model")
    out.mkdir()
    sha = source_digest(report)
    qa = run_visual_qa(report)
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
    status = ("proposed" if ops and built["verification"]["net_improvement_verified"]
              else "no_spacing_edit_needed" if qa["static_status"] == "clean" and not built["held"]
              else "held")
    applied = {"status": status}
    if ops:
        if status != "proposed":
            raise ValueError("unverified spacing proposal")
        plan_path = out/"spacing-plan.json"
        plan_path.write_bytes(_bytes(built["plan"]))
        if repair:
            candidate = out/"candidate"/report.name
            candidate.parent.mkdir()
            if source_digest(report) != sha:
                raise ValueError("source changed before candidate repair")
            response = repair_candidate(str(plan_path), str(report), str(candidate),
                                        run_root=str(out/"runs"), run_id="spacing",
                                        authoring_backend=backend)
            applied = {"status": "repair_blocked", "repair_result": response}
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
                    if (guard["status"] == "pass" and after["source_sha256"] == candidate_sha
                            and source_digest(candidate) == candidate_sha
                            and actual_layout == built["verification"]["after_layout_finding_count"]):
                        applied.update(status="source_verified_candidate",
                                       candidate=candidate.relative_to(out).as_posix())
    if source_digest(report) != sha:
        raise ValueError("original changed during design probe")
    evidence = {"visual_qa": qa, "story_triage": story, "spacing_repair": applied}
    raw = _bytes(evidence)
    (out/"details.json").write_bytes(raw)
    return compact_feedback(evidence, hashlib.sha256(raw).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repair", action="store_true", help="materialize disposable candidate only")
    args = parser.parse_args()
    try:
        result = probe(args.report,args.out,repair=args.repair)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        print(_bytes({"prototype": True, "status": "blocked",
                      "reason": "design probe could not complete; inspect local diagnostics"}).decode("utf-8"))
        return 2
    print(_bytes(result).decode("utf-8"))
    return 2 if result["spacing"]["status"] == "repair_blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
