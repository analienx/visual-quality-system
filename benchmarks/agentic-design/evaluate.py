"""Independent correctness oracle evaluator and blind reviewer packet assembler.

Never uses VQS scores, repair acceptance, or VQS internal rules as the primary
judge. Enforces strict blinding and leak verification on every reviewer packet.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import sys
from pathlib import Path
from typing import Any

BENCHMARK_DIR = Path(__file__).resolve().parent
if str(BENCHMARK_DIR) not in sys.path:
    sys.path.insert(0, str(BENCHMARK_DIR))

from adapters.desktop_preview import validate_with_authoring_cli
from common import (
    BENCHMARK_ROOT,
    REPO_ROOT,
    BenchmarkDataError,
    atomic_write_json,
    hash_directory,
    load_json,
    resolve_pbip_parts,
    sanitize_text,
    utc_now_iso,
)

_LEAK_PATTERNS = [
    re.compile(r"\bvqs\b", re.IGNORECASE),
    re.compile(r"vqs[-_]mcp|vqs[-_]design|vqs_adopted|vqs_calls", re.IGNORECASE),
    re.compile(r"\barm_[ab]\b|\brealistic_baseline\b|\bvqs_available\b", re.IGNORECASE),
    re.compile(r"\btreatment\b|\bcontrol_arm\b", re.IGNORECASE),
    re.compile(r"[A-Za-z]:\\[^\s\"']+"),
    re.compile(r"/(?:Users|home|tmp|var|private)/[^\s\"']+"),
    re.compile(r"sk-ant-|sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}"),
]
_FORBIDDEN_PACKET_KEYS = {
    "arm",
    "arm_label",
    "vqs_adopted",
    "vqs_calls",
    "adapter",
    "sanitized_events",
    "attempts",
    "usage",
    "cost_usd",
    "run_id",
}


class BlindPacketLeakError(ValueError):
    """Raised when a blind evaluator packet contains treatment or path leakage."""


def _read_page_visuals(report_dir: Path) -> tuple[list[str], dict[str, dict[str, Any]], list[str]]:
    """Independently parse PBIR pages.json, page.json, and visual.json files."""
    errors: list[str] = []
    pages_dir = report_dir / "definition" / "pages"
    pages_idx_path = pages_dir / "pages.json"
    if not pages_idx_path.is_file():
        return [], {}, ["missing definition/pages/pages.json"]

    try:
        pages_idx = load_json(pages_idx_path)
    except BenchmarkDataError as exc:
        return [], {}, [str(exc)]
    if not isinstance(pages_idx, dict) or not isinstance(pages_idx.get("pageOrder"), list):
        return [], {}, ["malformed pages.json: missing pageOrder list"]

    page_order = [str(p) for p in pages_idx["pageOrder"]]
    pages_map: dict[str, dict[str, Any]] = {}

    for pid in page_order:
        pdir = pages_dir / pid
        pfile = pdir / "page.json"
        if not pfile.is_file():
            errors.append(f"missing page.json for page {pid}")
            continue
        try:
            pdoc = load_json(pfile)
        except BenchmarkDataError as exc:
            errors.append(str(exc))
            continue
        if not isinstance(pdoc, dict):
            errors.append(f"page.json is not an object for page {pid}")
            continue

        visuals: dict[str, dict[str, Any]] = {}
        vroot = pdir / "visuals"
        if vroot.is_dir():
            for vdir in sorted(d for d in vroot.iterdir() if d.is_dir()):
                vfile = vdir / "visual.json"
                if not vfile.is_file():
                    errors.append(f"missing visual.json in {pid}/{vdir.name}")
                    continue
                try:
                    vdoc = load_json(vfile)
                except BenchmarkDataError as exc:
                    errors.append(str(exc))
                    continue
                if not isinstance(vdoc, dict) or not isinstance(vdoc.get("position"), dict):
                    errors.append(f"invalid visual.json structure in {pid}/{vdir.name}")
                    continue
                visuals[vdir.name] = vdoc
        pages_map[pid] = {"page": pdoc, "visuals": visuals, "dir": pdir}

    return page_order, pages_map, errors


def _extract_visual_query_signature(vdoc: dict[str, Any]) -> tuple[str | None, str]:
    vis = vdoc.get("visual") if isinstance(vdoc.get("visual"), dict) else {}
    vtype = vis.get("visualType") if isinstance(vis.get("visualType"), str) else None
    qstate = vis.get("query", {}).get("queryState") if isinstance(vis.get("query"), dict) else None
    sig = hashlib.sha256(json.dumps(qstate, sort_keys=True).encode("utf-8")).hexdigest()
    return vtype, sig


def _evaluate_dax_scenarios(
    scenarios: list[dict[str, Any]],
    live_dax_results: dict[str, dict[str, float]] | None,
) -> dict[str, Any]:
    if not scenarios:
        return {"status": "NOT_RUN", "reason": "no DAX numeric scenarios configured for task"}
    if not live_dax_results:
        return {
            "status": "NOT_RUN",
            "reason": "live Desktop/Modeling MCP DAX execution not attached (never inferred statically)",
        }
    failures: list[str] = []
    checked = 0
    for sc in scenarios:
        sid = sc["scenario_id"]
        observed = live_dax_results.get(sid)
        if not isinstance(observed, dict):
            failures.append(f"missing live DAX results for scenario {sid}")
            continue
        for meas in sc.get("measures", []):
            name = meas["name"]
            expected = float(meas["expected"])
            tol = float(meas.get("abs_tol", 0.0))
            if name not in observed or observed[name] is None:
                failures.append(f"{sid}: missing measure {name}")
                continue
            actual = float(observed[name])
            checked += 1
            if abs(actual - expected) > tol:
                failures.append(f"{sid}: {name} expected {expected} +/- {tol}, got {actual}")
    if failures:
        return {"status": "FAIL", "reason": "; ".join(failures), "checked_measures": checked}
    return {"status": "PASS", "reason": f"all {checked} live DAX measures within tolerance"}


def evaluate_run_record(
    record: dict[str, Any],
    *,
    oracle: dict[str, Any],
    trial_dir: Path,
    repo_root: Path = REPO_ROOT,
    run_authoring_cli: bool = True,
    live_dax_results: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Run independent correctness oracle checks on one completed or failed run."""
    checks: dict[str, dict[str, Any]] = {}

    # 1. Agent completion check
    agent_ok = record.get("agent_status") == "completed"
    checks["agent_completed"] = {
        "status": "PASS" if agent_ok else "FAIL",
        "reason": record.get("stop_reason") or str(record.get("agent_status")),
    }

    # 2. Original immutability check
    orig_ok = record.get("original_unchanged") is True
    checks["original_preserved"] = {
        "status": "PASS" if orig_ok else "FAIL",
        "reason": "baseline source digest unchanged" if orig_ok else "original PBIP modified",
    }

    final_rel = record.get("final_workspace_relpath")
    final_pbip = (trial_dir / final_rel) if isinstance(final_rel, str) else None
    source_pbip = (repo_root / record["source_pbip_relpath"]).resolve()

    if not agent_ok or final_pbip is None or not final_pbip.is_file():
        for gate in (
            "pbir_json_parseable",
            "required_pages_present",
            "min_visuals_per_page",
            "protected_visuals_preserved",
            "protected_unchanged_pages",
            "semantic_model_preserved",
            "microsoft_authoring_cli",
            "dax_numeric_scenarios",
        ):
            checks[gate] = {"status": "NOT_RUN", "reason": "no completed deliverable artifact"}
        return _finalize_eval(record, checks)

    try:
        cand_parts = resolve_pbip_parts(final_pbip)
        base_parts = resolve_pbip_parts(source_pbip)
    except BenchmarkDataError as exc:
        checks["pbir_json_parseable"] = {"status": "FAIL", "reason": sanitize_text(str(exc))}
        for gate in (
            "required_pages_present",
            "min_visuals_per_page",
            "protected_visuals_preserved",
            "protected_unchanged_pages",
            "semantic_model_preserved",
            "microsoft_authoring_cli",
            "dax_numeric_scenarios",
        ):
            checks[gate] = {"status": "NOT_RUN", "reason": "PBIP resolution failed"}
        return _finalize_eval(record, checks)

    cand_report = cand_parts["report_dir"]
    base_report = base_parts["report_dir"]
    assert cand_report is not None and base_report is not None

    # 3. Independent PBIR JSON structural parse
    cand_order, cand_pages, parse_errors = _read_page_visuals(cand_report)
    _, base_pages, _ = _read_page_visuals(base_report)
    checks["pbir_json_parseable"] = {
        "status": "PASS" if not parse_errors else "FAIL",
        "reason": "all PBIR JSON files valid" if not parse_errors else "; ".join(parse_errors[:5]),
    }

    # 4. Required pages present
    req_pages = list(oracle.get("required_pages", []))
    missing_pages = [p for p in req_pages if p not in cand_pages or p not in cand_order]
    checks["required_pages_present"] = {
        "status": "PASS" if not missing_pages else "FAIL",
        "reason": "all required pages present" if not missing_pages else f"missing pages: {missing_pages}",
    }

    # 5. Minimum visual counts per page
    min_visuals = oracle.get("min_visuals_per_page") or {}
    count_fails = [
        f"{p}: {len(cand_pages.get(p, {}).get('visuals', {}))} < {req_n}"
        for p, req_n in min_visuals.items()
        if len(cand_pages.get(p, {}).get("visuals", {})) < int(req_n)
    ]
    checks["min_visuals_per_page"] = {
        "status": "PASS" if not count_fails else "FAIL",
        "reason": "visual count floors met" if not count_fails else "; ".join(count_fails),
    }

    # 6. Protected visuals preserved (presence + visualType + queryState binding)
    prot_fails: list[str] = []
    for pid, vids in (oracle.get("protected_visuals") or {}).items():
        base_vis = base_pages.get(pid, {}).get("visuals", {})
        cand_vis = cand_pages.get(pid, {}).get("visuals", {})
        for vid in vids:
            if vid not in cand_vis:
                prot_fails.append(f"deleted protected visual {pid}/{vid}")
                continue
            if vid in base_vis:
                b_type, b_sig = _extract_visual_query_signature(base_vis[vid])
                c_type, c_sig = _extract_visual_query_signature(cand_vis[vid])
                if b_type != c_type:
                    prot_fails.append(f"visualType changed on {pid}/{vid}: {b_type} -> {c_type}")
                elif b_sig != c_sig:
                    prot_fails.append(f"semantic query binding changed on protected visual {pid}/{vid}")
    checks["protected_visuals_preserved"] = {
        "status": "PASS" if not prot_fails else "FAIL",
        "reason": "protected visuals & bindings preserved" if not prot_fails else "; ".join(prot_fails),
    }

    # 7. Protected unchanged pages (Category E restraint gate)
    unchanged_fails: list[str] = []
    for pid in oracle.get("protected_unchanged_pages") or []:
        b_dir = base_report / "definition" / "pages" / pid
        c_dir = cand_report / "definition" / "pages" / pid
        if not c_dir.is_dir():
            unchanged_fails.append(f"protected page missing: {pid}")
        elif b_dir.is_dir() and hash_directory(b_dir) != hash_directory(c_dir):
            unchanged_fails.append(f"protected page modified: {pid}")
    checks["protected_unchanged_pages"] = {
        "status": "PASS" if not unchanged_fails else "FAIL",
        "reason": "protected pages untouched" if not unchanged_fails else "; ".join(unchanged_fails),
    }

    # 8. Semantic model preservation
    if oracle.get("forbid_model_changes"):
        base_m = (record.get("baseline_hashes") or {}).get("model_source_sha256")
        cand_m = (record.get("final_hashes") or {}).get("model_source_sha256")
        m_ok = base_m is not None and base_m == cand_m
        checks["semantic_model_preserved"] = {
            "status": "PASS" if m_ok else "FAIL",
            "reason": "TMDL model digest unchanged" if m_ok else "semantic model altered or unreadable",
        }
    else:
        checks["semantic_model_preserved"] = {
            "status": "NOT_RUN",
            "reason": "model changes permitted by task oracle",
        }

    # 9. Official Microsoft Report Authoring CLI structural check
    if run_authoring_cli and oracle.get("require_authoring_cli_valid", True):
        checks["microsoft_authoring_cli"] = validate_with_authoring_cli(cand_report)
    else:
        checks["microsoft_authoring_cli"] = {
            "status": "NOT_RUN",
            "reason": "authoring CLI validation skipped by caller",
        }

    # 10. Live DAX numeric scenarios (NEVER falsely PASS statically)
    checks["dax_numeric_scenarios"] = _evaluate_dax_scenarios(
        list(oracle.get("dax_numeric_scenarios") or []),
        live_dax_results,
    )

    return _finalize_eval(record, checks)


def _finalize_eval(record: dict[str, Any], checks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    mandatory_offline = (
        "agent_completed",
        "original_preserved",
        "pbir_json_parseable",
        "required_pages_present",
        "min_visuals_per_page",
        "protected_visuals_preserved",
        "protected_unchanged_pages",
        "semantic_model_preserved",
    )
    failed_gates = [name for name, res in checks.items() if res["status"] == "FAIL"]
    not_run_gates = [name for name, res in checks.items() if res["status"] == "NOT_RUN"]
    mandatory_pass = all(checks[g]["status"] == "PASS" for g in mandatory_offline)
    qualified = mandatory_pass and not failed_gates
    return {
        "schema": "vqs.agentic-design-eval/1",
        "evaluated_at_utc": utc_now_iso(),
        "run_id": record["run_id"],
        "pair_id": record["pair_id"],
        "task_id": record["task_id"],
        "category": record["category"],
        "arm": record["arm"],
        "repetition": record["repetition"],
        "agent_status": record["agent_status"],
        "failure_classification": record.get("failure_classification"),
        "correctness_qualified": qualified,
        "failed_gates": failed_gates,
        "unverified_gates": not_run_gates,
        "checks": checks,
    }


def verify_blind_packet(packet: dict[str, Any]) -> None:
    """Fail closed if a blind reviewer packet leaks treatment, logs, paths, or secrets."""

    def _walk_keys(obj: Any, path: str = "") -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in _FORBIDDEN_PACKET_KEYS:
                    raise BlindPacketLeakError(f"forbidden metadata key in blind packet: {path}.{k}")
                _walk_keys(v, f"{path}.{k}")
        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                _walk_keys(item, f"{path}[{idx}]")

    _walk_keys(packet)
    serialized = json.dumps(packet, sort_keys=True, ensure_ascii=False)
    for pattern in _LEAK_PATTERNS:
        match = pattern.search(serialized)
        if match:
            raise BlindPacketLeakError(
                f"blind packet leak detected ({pattern.pattern!r}): matched {match.group(0)!r}"
            )


def _opaque_id(prefix: str, seed_material: str) -> str:
    return f"{prefix}-{hashlib.sha256(seed_material.encode('utf-8')).hexdigest()[:10]}"


def assemble_blind_packets(
    *,
    trial_dir: Path,
    corpus: dict[str, Any],
    out_dir: Path,
    blinding_seed: int = 20261210,
) -> dict[str, Any]:
    """Build anonymized counterbalanced left/right packets and separate unblinding key."""
    records_dir = trial_dir / "records"
    if not records_dir.is_dir():
        raise BenchmarkDataError(f"missing records directory: {records_dir}")

    tasks_by_id = {t["task_id"]: t for t in corpus["tasks"]}
    by_pair: dict[str, dict[str, dict[str, Any]]] = {}
    for rfile in sorted(records_dir.glob("*.json")):
        rec = load_json(rfile)
        pair_id = rec["pair_id"]
        arm = rec["arm"]
        by_pair.setdefault(pair_id, {})[arm] = rec

    rng = random.Random(blinding_seed)
    pair_ids = sorted(by_pair.keys())
    half = len(pair_ids) // 2
    sides = [("A", "B")] * half + [("B", "A")] * (len(pair_ids) - half)
    rng.shuffle(sides)

    packets_root = out_dir / "blind_packets"
    packets_root.mkdir(parents=True, exist_ok=True)
    unblinding_key: dict[str, Any] = {
        "schema": "vqs.agentic-design-unblinding-key/1",
        "blinding_seed": blinding_seed,
        "keep_private_until_review_complete": True,
        "packets": {},
    }
    packet_summaries: list[dict[str, Any]] = []

    for pair_id, (left_arm, right_arm) in zip(pair_ids, sides):
        arms = by_pair[pair_id]
        if "A" not in arms or "B" not in arms:
            continue
        left_rec = arms[left_arm]
        right_rec = arms[right_arm]
        task_id = left_rec["task_id"]
        task = tasks_by_id[task_id]

        packet_id = _opaque_id("pkt", f"{blinding_seed}:{pair_id}")
        left_id = _opaque_id("item", f"{blinding_seed}:{pair_id}:left")
        right_id = _opaque_id("item", f"{blinding_seed}:{pair_id}:right")
        pkt_dir = packets_root / packet_id
        pkt_dir.mkdir(parents=True, exist_ok=True)

        def _stage_images(rec: dict[str, Any], item_id: str, dest_root: Path) -> list[dict[str, str]]:
            cap = rec.get("capture")
            if not isinstance(cap, dict) or not isinstance(cap.get("pages"), dict):
                return []
            src_renders = trial_dir / "runs" / rec["run_id"] / "renders"
            dst_dir = dest_root / item_id
            dst_dir.mkdir(parents=True, exist_ok=True)
            entries: list[dict[str, str]] = []
            for page_id, meta in sorted(cap["pages"].items()):
                src_file = src_renders / meta["file"]
                if src_file.is_file():
                    dst_name = f"{page_id}.png"
                    shutil.copy2(src_file, dst_dir / dst_name)
                    entries.append(
                        {"page_id": page_id, "image_relpath": f"{item_id}/{dst_name}", "sha256": meta["sha256"]}
                    )
            return entries

        left_imgs = _stage_images(left_rec, left_id, pkt_dir)
        right_imgs = _stage_images(right_rec, right_id, pkt_dir)

        packet = {
            "schema": "agentic-design-blind-packet/1",
            "packet_id": packet_id,
            "task_id": task_id,
            "category": task["category"],
            "domain": task.get("domain"),
            "brief": {
                "audience": task.get("audience"),
                "user_questions": task.get("user_questions", []),
                "design_intent": task.get("design_intent"),
                "protected_semantics": task.get("protected_semantics", []),
                "protected_regions": task.get("protected_regions", []),
                "required_pages": task.get("required_pages", []),
                "rubric_anchors": task.get("rubric_anchors"),
            },
            "candidates": {
                "left": {"item_id": left_id, "screenshots": left_imgs},
                "right": {"item_id": right_id, "screenshots": right_imgs},
            },
        }
        verify_blind_packet(packet)
        atomic_write_json(pkt_dir / "packet.json", packet)

        unblinding_key["packets"][packet_id] = {
            "pair_id": pair_id,
            "task_id": task_id,
            "repetition": left_rec["repetition"],
            "left": {"item_id": left_id, "arm": left_arm, "run_id": left_rec["run_id"]},
            "right": {"item_id": right_id, "arm": right_arm, "run_id": right_rec["run_id"]},
        }
        packet_summaries.append(
            {"packet_id": packet_id, "task_id": task_id, "left_item_id": left_id, "right_item_id": right_id}
        )

    atomic_write_json(out_dir / "private_unblinding_key.json", unblinding_key)
    return {
        "packet_count": len(packet_summaries),
        "packets": packet_summaries,
        "unblinding_key_file": "private_unblinding_key.json",
    }


def evaluate_trial(
    *,
    trial_dir: Path,
    corpus_path: Path,
    oracles_path: Path,
    out_dir: Path,
    repo_root: Path = REPO_ROOT,
    run_authoring_cli: bool = True,
    blinding_seed: int = 20261210,
) -> dict[str, Any]:
    """Evaluate all runs in a trial against separate oracles and build blind packets."""
    corpus = load_json(corpus_path)
    oracles = load_json(oracles_path)["oracles"]
    records_dir = trial_dir / "records"
    if not records_dir.is_dir():
        raise BenchmarkDataError(f"missing trial records directory: {records_dir}")

    out_dir = Path(out_dir)
    evals_dir = out_dir / "evaluations"
    evals_dir.mkdir(parents=True, exist_ok=True)

    evaluations: list[dict[str, Any]] = []
    for rfile in sorted(records_dir.glob("*.json")):
        rec = load_json(rfile)
        tid = rec["task_id"]
        if tid not in oracles:
            raise BenchmarkDataError(f"no oracle defined for task {tid}")
        ev = evaluate_run_record(
            rec,
            oracle=oracles[tid],
            trial_dir=trial_dir,
            repo_root=repo_root,
            run_authoring_cli=run_authoring_cli,
        )
        atomic_write_json(evals_dir / f"{rec['run_id']}.json", ev)
        evaluations.append(ev)

    packets = assemble_blind_packets(
        trial_dir=trial_dir,
        corpus=corpus,
        out_dir=out_dir,
        blinding_seed=blinding_seed,
    )
    summary = {
        "schema": "vqs.agentic-design-eval-summary/1",
        "evaluated_at_utc": utc_now_iso(),
        "run_count": len(evaluations),
        "qualified_count": sum(1 for e in evaluations if e["correctness_qualified"]),
        "disqualified_count": sum(1 for e in evaluations if not e["correctness_qualified"]),
        "packet_count": packets["packet_count"],
        "evaluations": [
            {
                "run_id": e["run_id"],
                "arm": e["arm"],
                "correctness_qualified": e["correctness_qualified"],
                "failed_gates": e["failed_gates"],
                "unverified_gates": e["unverified_gates"],
            }
            for e in evaluations
        ],
    }
    atomic_write_json(out_dir / "evaluation_summary.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #220 independent oracle & blind packet builder.")
    parser.add_argument("--trial-dir", required=True)
    parser.add_argument("--corpus", default=str(BENCHMARK_ROOT / "tasks" / "pilot_corpus.json"))
    parser.add_argument("--oracles", default=str(BENCHMARK_ROOT / "tasks" / "oracles" / "pilot_oracles.json"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--skip-authoring-cli", action="store_true")
    parser.add_argument("--blinding-seed", type=int, default=20261210)
    args = parser.parse_args(argv)

    summary = evaluate_trial(
        trial_dir=Path(args.trial_dir),
        corpus_path=Path(args.corpus),
        oracles_path=Path(args.oracles),
        out_dir=Path(args.out),
        run_authoring_cli=not args.skip_authoring_cli,
        blinding_seed=args.blinding_seed,
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
