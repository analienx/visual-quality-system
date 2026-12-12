"""Paired task-cluster statistical analysis for Issue #220.

Reads frozen protocol/records/evaluations/blind reviewer ratings, validates
coverage and pair integrity, computes failure-aware and raw design scores,
stratified task-cluster bootstrap CIs, one-sided non-inferiority bounds,
censored equal-quality resource metrics, inter-rater agreement (ICC + ordinal),
pilot power estimates, and emits machine-readable JSON + Markdown summaries.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from pathlib import Path
from typing import Any

BENCHMARK_DIR = Path(__file__).resolve().parent
if str(BENCHMARK_DIR) not in sys.path:
    sys.path.insert(0, str(BENCHMARK_DIR))

from common import (
    BENCHMARK_ROOT,
    BenchmarkDataError,
    atomic_write_json,
    load_json,
    utc_now_iso,
)


def compute_weighted_rubric_score(
    ratings: dict[str, int | float],
    rubric: dict[str, Any],
) -> float:
    """Compute 0-100 weighted rubric score from 0-4 dimension ratings."""
    if not isinstance(ratings, dict):
        raise BenchmarkDataError("ratings must be a dict")
    total = 0.0
    for dim in rubric["dimensions"]:
        dim_id = dim["id"]
        weight = float(dim["weight"])
        if dim_id not in ratings or ratings[dim_id] is None:
            raise BenchmarkDataError(f"missing rating for dimension {dim_id}")
        val = float(ratings[dim_id])
        if not (0.0 <= val <= 4.0):
            raise BenchmarkDataError(f"rating out of range [0, 4] for {dim_id}: {val}")
        total += weight * (val / 4.0)
    return round(total, 4)


def stratified_cluster_bootstrap(
    task_rows: list[dict[str, Any]],
    *,
    value_key: str,
    resamples: int = 5000,
    seed: int = 20261209,
    ci_level: float = 0.95,
) -> dict[str, float | int | None]:
    """Stratified paired task-cluster bootstrap (resamples independent tasks within category)."""
    valid = [r for r in task_rows if r.get(value_key) is not None]
    n_tasks = len(valid)
    if n_tasks == 0:
        return {
            "n_tasks": 0,
            "mean": None,
            "ci_low": None,
            "ci_high": None,
            "one_sided_lower_95": None,
            "one_sided_upper_95": None,
        }
    point = sum(float(r[value_key]) for r in valid) / n_tasks
    if n_tasks == 1:
        return {
            "n_tasks": 1,
            "mean": round(point, 4),
            "ci_low": round(point, 4),
            "ci_high": round(point, 4),
            "one_sided_lower_95": round(point, 4),
            "one_sided_upper_95": round(point, 4),
        }

    strata: dict[str, list[float]] = {}
    for row in valid:
        cat = str(row.get("category", "ALL"))
        strata.setdefault(cat, []).append(float(row[value_key]))

    rng = random.Random(seed)
    draws: list[float] = []
    for _ in range(resamples):
        acc = 0.0
        for vals in strata.values():
            k = len(vals)
            for _j in range(k):
                acc += vals[rng.randrange(k)]
        draws.append(acc / n_tasks)
    draws.sort()

    def _pct(p: float) -> float:
        idx = min(len(draws) - 1, max(0, round(p * (len(draws) - 1))))
        return round(draws[idx], 4)

    alpha = 1.0 - ci_level
    return {
        "n_tasks": n_tasks,
        "mean": round(point, 4),
        "ci_low": _pct(alpha / 2.0),
        "ci_high": _pct(1.0 - alpha / 2.0),
        "one_sided_lower_95": _pct(0.05),
        "one_sided_upper_95": _pct(0.95),
    }


def compute_icc_two_way_random(matrix: list[list[float]]) -> dict[str, float | int | None]:
    """Compute ICC(2,1) and ICC(2,k) absolute agreement on an n_items x k_raters matrix."""
    n = len(matrix)
    if n < 2:
        return {"n_items": n, "k_raters": 0, "icc_2_1": None, "icc_2_k": None}
    k = len(matrix[0])
    if k < 2 or any(len(row) != k for row in matrix):
        return {"n_items": n, "k_raters": k, "icc_2_1": None, "icc_2_k": None}

    grand = sum(v for row in matrix for v in row) / (n * k)
    row_means = [sum(row) / k for row in matrix]
    col_means = [sum(matrix[i][j] for i in range(n)) / n for j in range(k)]

    ss_r = k * sum((rm - grand) ** 2 for rm in row_means)
    ss_c = n * sum((cm - grand) ** 2 for cm in col_means)
    ss_e = sum(
        (matrix[i][j] - row_means[i] - col_means[j] + grand) ** 2
        for i in range(n)
        for j in range(k)
    )
    ms_r = ss_r / (n - 1)
    ms_c = ss_c / (k - 1)
    ms_e = ss_e / ((n - 1) * (k - 1))

    denom_1 = ms_r + (k - 1) * ms_e + (k * (ms_c - ms_e) / n)
    denom_k = ms_r + ((ms_c - ms_e) / n)
    icc_2_1 = round((ms_r - ms_e) / denom_1, 4) if denom_1 > 0 else None
    icc_2_k = round((ms_r - ms_e) / denom_k, 4) if denom_k > 0 else None
    return {"n_items": n, "k_raters": k, "icc_2_1": icc_2_1, "icc_2_k": icc_2_k}


def compute_ordinal_agreement(matrix: list[list[float]]) -> float | None:
    """Quadratic weighted agreement (Krippendorff-style alpha on 0-100 scale)."""
    if len(matrix) < 2 or len(matrix[0]) < 2:
        return None
    k = len(matrix[0])
    all_vals = [v for row in matrix for v in row]
    if len(set(all_vals)) <= 1:
        return 1.0
    # Observed within-item squared disagreement
    d_o_sum = 0.0
    d_o_pairs = 0
    for row in matrix:
        for i in range(k):
            for j in range(i + 1, k):
                d_o_sum += (row[i] - row[j]) ** 2
                d_o_pairs += 1
    d_o = d_o_sum / d_o_pairs if d_o_pairs else 0.0
    # Expected total squared disagreement across all ratings (2 * sample variance)
    mean_all = sum(all_vals) / len(all_vals)
    var_all = sum((v - mean_all) ** 2 for v in all_vals) / (len(all_vals) - 1)
    d_e = 2.0 * var_all
    if d_e <= 0:
        return 1.0
    return round(1.0 - (d_o / d_e), 4)


def estimate_required_tasks_for_power(
    paired_deltas: list[float],
    *,
    target_effect: float = 5.0,
) -> dict[str, Any]:
    """Pilot paired-difference power calculation for 80% and 90% power (two-sided alpha=0.05)."""
    if len(paired_deltas) < 2 or target_effect <= 0:
        return {
            "pilot_tasks": len(paired_deltas),
            "paired_sd": None,
            "target_effect": target_effect,
            "tasks_for_80pct_power": None,
            "tasks_for_90pct_power": None,
        }
    sd = statistics.stdev(paired_deltas)
    if sd == 0.0:
        return {
            "pilot_tasks": len(paired_deltas),
            "paired_sd": 0.0,
            "target_effect": target_effect,
            "tasks_for_80pct_power": 2,
            "tasks_for_90pct_power": 2,
        }
    z_alpha = 1.959963984540054
    z_80 = 0.8416212335729143
    z_90 = 1.2815515655446004
    n80 = max(2, math.ceil(((z_alpha + z_80) * sd / target_effect) ** 2))
    n90 = max(2, math.ceil(((z_alpha + z_90) * sd / target_effect) ** 2))
    return {
        "pilot_tasks": len(paired_deltas),
        "paired_sd": round(sd, 4),
        "target_effect": target_effect,
        "tasks_for_80pct_power": n80,
        "tasks_for_90pct_power": n90,
    }


def _pct_delta(a_val: float | None, b_val: float | None) -> float | None:
    if a_val is None or b_val is None or a_val <= 0:
        return None
    return round(((b_val - a_val) / a_val) * 100.0, 4)


def analyze_experiment(
    *,
    protocol: dict[str, Any],
    rubric: dict[str, Any],
    run_records: list[dict[str, Any]],
    evaluations: list[dict[str, Any]],
    review_forms: list[dict[str, Any]],
    unblinding_key: dict[str, Any],
    bootstrap_resamples: int | None = None,
) -> dict[str, Any]:
    """Validate coverage/integrity and run full Issue #220 paired task-cluster analysis."""
    # 1. Validate uniqueness and index run records
    seen_slots: set[tuple[str, int, str]] = set()
    records_by_run: dict[str, dict[str, Any]] = {}
    for rec in run_records:
        if not isinstance(rec, dict) or not all(k in rec for k in ("run_id", "task_id", "arm", "repetition")):
            raise BenchmarkDataError("malformed run record: missing required identity fields")
        slot = (str(rec["task_id"]), int(rec["repetition"]), str(rec["arm"]))
        if slot in seen_slots:
            raise BenchmarkDataError(f"duplicate run record for slot {slot}")
        seen_slots.add(slot)
        records_by_run[rec["run_id"]] = rec

    evals_by_run = {e["run_id"]: e for e in evaluations}
    packets_map = (unblinding_key or {}).get("packets") or {}

    # 2. Unblind reviewer forms and aggregate per run
    run_scores_by_reviewer: dict[str, dict[str, float]] = {}
    run_dim_scores: dict[str, dict[str, list[float]]] = {}
    pair_preferences: dict[str, list[str]] = {}
    reviewer_types: set[str] = set()

    for form in review_forms:
        pkt_id = form.get("packet_id")
        if pkt_id not in packets_map:
            raise BenchmarkDataError(f"review form references unknown packet_id: {pkt_id}")
        key_entry = packets_map[pkt_id]
        rev_id = str(form.get("reviewer_pseudonym") or "unknown")
        reviewer_types.add(str(form.get("reviewer_type") or "unknown"))

        for side in ("left", "right"):
            run_id = key_entry[side]["run_id"]
            ratings = form.get(f"{side}_ratings")
            if ratings is None:
                continue
            score = compute_weighted_rubric_score(ratings, rubric)
            run_scores_by_reviewer.setdefault(run_id, {})[rev_id] = score
            for dim in rubric["dimensions"]:
                did = dim["id"]
                run_dim_scores.setdefault(run_id, {}).setdefault(did, []).append(float(ratings[did]))

        pref = form.get("preference")
        if pref in ("left", "right", "tie"):
            mapped = "tie" if pref == "tie" else key_entry[pref]["arm"]
            pair_preferences.setdefault(key_entry["pair_id"], []).append(mapped)

    # 3. Pair matching and coverage audit
    pairs: dict[str, dict[str, dict[str, Any]]] = {}
    for rec in run_records:
        pairs.setdefault(rec["pair_id"], {})[rec["arm"]] = rec

    complete_pair_ids = sorted(pid for pid, arms in pairs.items() if "A" in arms and "B" in arms)
    incomplete_pair_ids = sorted(pid for pid, arms in pairs.items() if not ("A" in arms and "B" in arms))

    # 4. Per-run derived metrics (failure-aware primary vs raw evaluable sensitivity)
    target_q = float(protocol["evaluation"]["equal_quality_target_score"])
    unqual_score = float(protocol["evaluation"]["unqualified_failure_aware_score"])

    run_rows: dict[str, dict[str, Any]] = {}
    for run_id, rec in records_by_run.items():
        ev = evals_by_run.get(run_id)
        qualified = bool(ev["correctness_qualified"]) if ev is not None else False
        rev_scores = list(run_scores_by_reviewer.get(run_id, {}).values())
        raw_score = round(sum(rev_scores) / len(rev_scores), 4) if rev_scores else None
        # Failure-aware primary score: 0.0 for unqualified/failed deliverables
        if not qualified:
            fa_score: float | None = unqual_score
        else:
            fa_score = raw_score
        usage = rec.get("usage") or {}
        reached_target = bool(qualified and raw_score is not None and raw_score >= target_q)
        run_rows[run_id] = {
            "run_id": run_id,
            "pair_id": rec["pair_id"],
            "task_id": rec["task_id"],
            "category": rec["category"],
            "arm": rec["arm"],
            "repetition": rec["repetition"],
            "agent_status": rec["agent_status"],
            "failure_classification": rec.get("failure_classification"),
            "correctness_qualified": qualified,
            "vqs_adopted": bool(rec.get("vqs_adopted", False)),
            "raw_design_score": raw_score,
            "failure_aware_score": fa_score,
            "reached_target": reached_target,
            "wall_seconds": float(rec.get("wall_seconds_total", 0.0)),
            "total_tokens": usage.get("total_tokens"),
            "cost_usd": usage.get("cost_usd"),
            "repair_attempts": int(usage.get("repair_attempts", 0) or 0),
        }

    # 5. Aggregate repeats within each (task_id, arm) so tasks are the independent cluster unit
    tasks_seen = sorted({pairs[pid]["A"]["task_id"] for pid in complete_pair_ids})
    task_clusters: list[dict[str, Any]] = []
    for tid in tasks_seen:
        t_pairs = [pid for pid in complete_pair_ids if pairs[pid]["A"]["task_id"] == tid]
        category = pairs[t_pairs[0]]["A"]["category"]
        a_rows = [run_rows[pairs[pid]["A"]["run_id"]] for pid in t_pairs]
        b_rows = [run_rows[pairs[pid]["B"]["run_id"]] for pid in t_pairs]

        def _mean_opt(rows: list[dict[str, Any]], key: str) -> float | None:
            vals = [float(r[key]) for r in rows if r.get(key) is not None]
            return round(sum(vals) / len(vals), 4) if vals else None

        fa_a = _mean_opt(a_rows, "failure_aware_score")
        fa_b = _mean_opt(b_rows, "failure_aware_score")
        raw_a = _mean_opt(a_rows, "raw_design_score")
        raw_b = _mean_opt(b_rows, "raw_design_score")
        comp_a = sum(1.0 for r in a_rows if r["correctness_qualified"]) / len(a_rows)
        comp_b = sum(1.0 for r in b_rows if r["correctness_qualified"]) / len(b_rows)
        tok_a = _mean_opt(a_rows, "total_tokens")
        tok_b = _mean_opt(b_rows, "total_tokens")
        cost_a = _mean_opt(a_rows, "cost_usd")
        cost_b = _mean_opt(b_rows, "cost_usd")
        wall_a = _mean_opt(a_rows, "wall_seconds")
        wall_b = _mean_opt(b_rows, "wall_seconds")

        # Task-level blind preference score in {1.0=B, 0.5=tie, 0.0=A}
        prefs = [p for pid in t_pairs for p in pair_preferences.get(pid, [])]
        b_pref_share = (
            round((sum(1.0 for p in prefs if p == "B") + 0.5 * sum(1.0 for p in prefs if p == "tie")) / len(prefs), 4)
            if prefs
            else None
        )

        task_clusters.append(
            {
                "task_id": tid,
                "category": category,
                "repetitions": len(t_pairs),
                "fa_a": fa_a,
                "fa_b": fa_b,
                "fa_delta": round(fa_b - fa_a, 4) if (fa_a is not None and fa_b is not None) else None,
                "raw_a": raw_a,
                "raw_b": raw_b,
                "raw_delta": round(raw_b - raw_a, 4) if (raw_a is not None and raw_b is not None) else None,
                "completion_a": round(comp_a * 100.0, 4),
                "completion_b": round(comp_b * 100.0, 4),
                "completion_delta_pp": round((comp_b - comp_a) * 100.0, 4),
                "tokens_a": tok_a,
                "tokens_b": tok_b,
                "tokens_pct_delta": _pct_delta(tok_a, tok_b),
                "cost_a": cost_a,
                "cost_b": cost_b,
                "cost_pct_delta": _pct_delta(cost_a, cost_b),
                "wall_a": wall_a,
                "wall_b": wall_b,
                "wall_pct_delta": _pct_delta(wall_a, wall_b),
                "b_pref_share": b_pref_share,
            }
        )

    # 6. Stratified task-cluster bootstrap 95% CIs
    stats_cfg = protocol["statistics"]
    n_boot = int(bootstrap_resamples or stats_cfg["bootstrap_resamples"])
    b_seed = int(stats_cfg["bootstrap_seed"])
    ci_level = float(stats_cfg["ci_level"])

    ci_fa = stratified_cluster_bootstrap(task_clusters, value_key="fa_delta", resamples=n_boot, seed=b_seed, ci_level=ci_level)
    ci_raw = stratified_cluster_bootstrap(task_clusters, value_key="raw_delta", resamples=n_boot, seed=b_seed + 1, ci_level=ci_level)
    ci_comp = stratified_cluster_bootstrap(task_clusters, value_key="completion_delta_pp", resamples=n_boot, seed=b_seed + 2, ci_level=ci_level)
    ci_tok_pct = stratified_cluster_bootstrap(task_clusters, value_key="tokens_pct_delta", resamples=n_boot, seed=b_seed + 3, ci_level=ci_level)
    ci_cost_pct = stratified_cluster_bootstrap(task_clusters, value_key="cost_pct_delta", resamples=n_boot, seed=b_seed + 4, ci_level=ci_level)
    ci_wall_pct = stratified_cluster_bootstrap(task_clusters, value_key="wall_pct_delta", resamples=n_boot, seed=b_seed + 5, ci_level=ci_level)

    # 7. Censored equal-quality reach accounting (never compare winners only)
    equal_quality: dict[str, Any] = {}
    for arm in ("A", "B"):
        rows = [run_rows[pairs[pid][arm]["run_id"]] for pid in complete_pair_ids]
        reached = [r for r in rows if r["reached_target"]]
        censored_n = len(rows) - len(reached)
        costs_all = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
        toks_all = [r["total_tokens"] for r in rows if r["total_tokens"] is not None]
        walls_reached = [r["wall_seconds"] for r in reached]
        costs_reached = [r["cost_usd"] for r in reached if r["cost_usd"] is not None]
        equal_quality[arm] = {
            "target_score": target_q,
            "total_runs": len(rows),
            "reached_count": len(reached),
            "censored_count": censored_n,
            "reach_rate": round(len(reached) / len(rows), 4) if rows else None,
            "conditional_mean_wall_seconds_among_reached": (
                round(sum(walls_reached) / len(walls_reached), 4) if walls_reached else None
            ),
            "conditional_mean_cost_usd_among_reached": (
                round(sum(costs_reached) / len(costs_reached), 6) if costs_reached else None
            ),
            "total_arm_cost_per_target_reached_usd": (
                round(sum(costs_all) / len(reached), 6) if (reached and len(costs_all) == len(rows)) else None
            ),
            "total_arm_tokens_per_target_reached": (
                round(sum(toks_all) / len(reached), 2) if (reached and len(toks_all) == len(rows)) else None
            ),
        }

    # 8. Blind preference totals (including ties)
    all_prefs = [p for pid in complete_pair_ids for p in pair_preferences.get(pid, [])]
    b_wins = sum(1 for p in all_prefs if p == "B")
    a_wins = sum(1 for p in all_prefs if p == "A")
    ties = sum(1 for p in all_prefs if p == "tie")
    non_ties = b_wins + a_wins
    preference_summary = {
        "total_votes": len(all_prefs),
        "b_wins": b_wins,
        "a_wins": a_wins,
        "ties": ties,
        "b_win_rate_including_ties": round(b_wins / len(all_prefs), 4) if all_prefs else None,
        "b_win_rate_non_ties": round(b_wins / non_ties, 4) if non_ties else None,
    }

    # 9. Inter-rater agreement on items scored by a common set of >=2 reviewers
    common_reviewers = sorted({rev for mp in run_scores_by_reviewer.values() for rev in mp})
    complete_matrix = [
        [run_scores_by_reviewer[rid][rev] for rev in common_reviewers]
        for rid in sorted(run_scores_by_reviewer)
        if all(rev in run_scores_by_reviewer[rid] for rev in common_reviewers)
    ]
    icc = compute_icc_two_way_random(complete_matrix)
    ordinal_alpha = compute_ordinal_agreement(complete_matrix)

    # 10. Failure breakdown and intention-to-treat VQS adoption
    arm_summaries: dict[str, Any] = {}
    for arm in ("A", "B"):
        rows = [run_rows[pairs[pid][arm]["run_id"]] for pid in complete_pair_ids]
        fa_vals = [r["failure_aware_score"] for r in rows if r["failure_aware_score"] is not None]
        raw_vals = [r["raw_design_score"] for r in rows if r["raw_design_score"] is not None]
        arm_summaries[arm] = {
            "runs": len(rows),
            "qualified_runs": sum(1 for r in rows if r["correctness_qualified"]),
            "qualified_completion_rate": round(sum(1 for r in rows if r["correctness_qualified"]) / len(rows), 4) if rows else None,
            "infra_failures": sum(1 for r in rows if r["failure_classification"] == "infrastructure_failure"),
            "design_or_execution_failures": sum(1 for r in rows if r["failure_classification"] == "design_or_execution_failure"),
            "correctness_disqualifications": sum(1 for r in rows if r["agent_status"] == "completed" and not r["correctness_qualified"]),
            "vqs_adoption_rate": round(sum(1 for r in rows if r["vqs_adopted"]) / len(rows), 4) if rows else None,
            "mean_failure_aware_score": round(sum(fa_vals) / len(fa_vals), 4) if fa_vals else None,
            "mean_raw_design_score": round(sum(raw_vals) / len(raw_vals), 4) if raw_vals else None,
        }

    # 11. Per-category subgroup deltas
    by_category: dict[str, Any] = {}
    for cat in sorted({c["category"] for c in task_clusters}):
        sub = [c for c in task_clusters if c["category"] == cat]
        deltas = [c["fa_delta"] for c in sub if c["fa_delta"] is not None]
        by_category[cat] = {
            "tasks": len(sub),
            "mean_fa_delta": round(sum(deltas) / len(deltas), 4) if deltas else None,
        }

    # 12. Go/No-Go route evaluation (strictly enforcing one-sided non-inferiority bounds!)
    thr = stats_cfg["provisional_thresholds"]
    verdict = _evaluate_go_no_go(
        ci_fa=ci_fa,
        ci_comp=ci_comp,
        ci_tok_pct=ci_tok_pct,
        ci_cost_pct=ci_cost_pct,
        ci_wall_pct=ci_wall_pct,
        thresholds=thr,
    )

    # 13. Pilot power estimation
    fa_deltas = [float(c["fa_delta"]) for c in task_clusters if c["fa_delta"] is not None]
    power = estimate_required_tasks_for_power(fa_deltas, target_effect=float(thr["quality_meaningful_delta"]))

    human_panel_present = "human" in reviewer_types
    evidence_label = (
        "blind_human_evaluated"
        if human_panel_present
        else "preliminary_ai_or_unscored_only"
    )

    return {
        "schema": "vqs.agentic-design-analysis/1",
        "analyzed_at_utc": utc_now_iso(),
        "experiment_id": protocol["experiment_id"],
        "evidence_label": evidence_label,
        "coverage": {
            "total_run_records": len(run_records),
            "complete_pairs": len(complete_pair_ids),
            "incomplete_pairs": incomplete_pair_ids,
            "independent_tasks": len(task_clusters),
        },
        "arms": arm_summaries,
        "paired_task_cluster_effects": {
            "failure_aware_design_score_delta": ci_fa,
            "raw_evaluable_design_score_delta": ci_raw,
            "qualified_completion_delta_pp": ci_comp,
            "total_tokens_pct_delta": ci_tok_pct,
            "cost_usd_pct_delta": ci_cost_pct,
            "wall_seconds_pct_delta": ci_wall_pct,
        },
        "equal_quality_censored": equal_quality,
        "blind_preference": preference_summary,
        "inter_rater_agreement": {**icc, "ordinal_alpha": ordinal_alpha},
        "by_category": by_category,
        "pilot_power_estimate": power,
        "go_no_go": verdict,
        "task_clusters": task_clusters,
    }


def _evaluate_go_no_go(
    *,
    ci_fa: dict[str, Any],
    ci_comp: dict[str, Any],
    ci_tok_pct: dict[str, Any],
    ci_cost_pct: dict[str, Any],
    ci_wall_pct: dict[str, Any],
    thresholds: dict[str, float],
) -> dict[str, Any]:
    fa_mean = ci_fa.get("mean")
    fa_lo = ci_fa.get("ci_low")
    fa_hi = ci_fa.get("ci_high")
    fa_ni_lb = ci_fa.get("one_sided_lower_95")
    comp_mean = ci_comp.get("mean")
    comp_ni_lb = ci_comp.get("one_sided_lower_95")
    tok_mean = ci_tok_pct.get("mean")
    tok_hi = ci_tok_pct.get("ci_high")
    wall_mean = ci_wall_pct.get("mean")
    wall_hi = ci_wall_pct.get("ci_high")
    cost_mean = ci_cost_pct.get("mean")

    ni_q_margin = float(thresholds["quality_non_inferiority_margin"])
    ni_c_margin = float(thresholds["completion_non_inferiority_margin_pp"])
    res_tol = float(thresholds["comparable_resource_tolerance_pct"])
    q_meaningful = float(thresholds["quality_meaningful_delta"])
    tok_meaningful = float(thresholds["tokens_meaningful_pct"])
    time_meaningful = float(thresholds["time_meaningful_pct"])
    rel_comp_pp = float(thresholds["reliability_benefit_completion_pp"])

    quality_non_inferior = fa_ni_lb is not None and fa_ni_lb > ni_q_margin
    completion_non_inferior = comp_ni_lb is not None and comp_ni_lb > ni_c_margin
    comparable_resources = (
        (wall_mean is None or wall_mean <= res_tol)
        and (cost_mean is None or cost_mean <= res_tol)
    )

    routes: list[str] = []
    notes: list[str] = []

    # Route 1: Quality gain
    if (
        fa_mean is not None
        and fa_lo is not None
        and fa_mean >= q_meaningful
        and fa_lo > 0.0
        and comparable_resources
        and completion_non_inferior
    ):
        routes.append("quality")
        if fa_lo >= q_meaningful:
            notes.append("Strong minimum-effect quality gain: 95% CI lower bound >= meaningful threshold.")
        else:
            notes.append("Directional quality gain: point estimate >= threshold and 95% CI excludes 0.")

    # Route 2: Efficiency gain (strictly requires one-sided non-inferiority on quality AND completion!)
    tok_saved = tok_mean is not None and tok_hi is not None and tok_mean <= tok_meaningful and tok_hi < 0.0
    time_saved = wall_mean is not None and wall_hi is not None and wall_mean <= time_meaningful and wall_hi < 0.0
    if (tok_saved or time_saved) and quality_non_inferior and completion_non_inferior:
        routes.append("efficiency")
        notes.append("Efficiency route met with one-sided quality and completion non-inferiority verified.")

    # Route 3: Reliability gain
    if (
        comp_mean is not None
        and ci_comp.get("ci_low") is not None
        and comp_mean >= rel_comp_pp
        and ci_comp["ci_low"] > 0.0
        and quality_non_inferior
        and comparable_resources
    ):
        routes.append("reliability")
        notes.append("Reliability route met: qualified completion improved with quality non-inferiority.")

    if routes:
        classification = "positive_" + "_and_".join(routes)
    elif fa_hi is not None and fa_hi < 0.0:
        classification = "negative"
        notes.append("95% CI for failure-aware design quality delta lies entirely below 0.")
    else:
        classification = "inconclusive"
        notes.append(
            "Predeclared quality/efficiency/reliability bounds not satisfied "
            "(non-significance is never treated as equivalence)."
        )

    return {
        "classification": classification,
        "routes_satisfied": routes,
        "quality_non_inferior": quality_non_inferior,
        "completion_non_inferior": completion_non_inferior,
        "comparable_resources": comparable_resources,
        "notes": notes,
    }


def render_markdown_report(summary: dict[str, Any]) -> str:
    """Render a concise, factual Markdown summary report (zero em/en dashes)."""
    cov = summary["coverage"]
    eff = summary["paired_task_cluster_effects"]
    fa = eff["failure_aware_design_score_delta"]
    comp = eff["qualified_completion_delta_pp"]
    tok = eff["total_tokens_pct_delta"]
    wall = eff["wall_seconds_pct_delta"]
    pref = summary["blind_preference"]
    icc = summary["inter_rater_agreement"]
    go = summary["go_no_go"]
    pwr = summary["pilot_power_estimate"]

    lines = [
        f"# Agentic Design Benchmark Analysis ({summary['experiment_id']})",
        "",
        f"- **Evidence status:** `{summary['evidence_label']}`",
        f"- **Coverage:** {cov['independent_tasks']} independent tasks, {cov['complete_pairs']} complete pairs ({len(cov['incomplete_pairs'])} incomplete)",
        f"- **Go/No-Go verdict:** `{go['classification']}`",
        "",
        "## Primary and secondary paired effects (B minus A)",
        "",
        "| Metric | Point estimate | 95% CI | One-sided 95% LB |",
        "| --- | ---: | --- | ---: |",
        f"| Failure-aware design score (0-100) | {fa['mean']} | [{fa['ci_low']}, {fa['ci_high']}] | {fa['one_sided_lower_95']} |",
        f"| Qualified completion (pp) | {comp['mean']} | [{comp['ci_low']}, {comp['ci_high']}] | {comp['one_sided_lower_95']} |",
        f"| Total tokens (% delta) | {tok['mean']} | [{tok['ci_low']}, {tok['ci_high']}] | {tok['one_sided_lower_95']} |",
        f"| Wall time (% delta) | {wall['mean']} | [{wall['ci_low']}, {wall['ci_high']}] | {wall['one_sided_lower_95']} |",
        "",
        "## Blind preference and reviewer agreement",
        "",
        f"- **Preference votes:** B={pref['b_wins']}, A={pref['a_wins']}, Ties={pref['ties']} (non-tie B rate={pref['b_win_rate_non_ties']})",
        f"- **Agreement:** ICC(2,1)={icc['icc_2_1']}, ICC(2,k)={icc['icc_2_k']}, ordinal_alpha={icc['ordinal_alpha']}",
        "",
        "## Pilot power estimate",
        "",
        f"- Paired SD={pwr['paired_sd']} -> 80% power tasks={pwr['tasks_for_80pct_power']}, 90% power tasks={pwr['tasks_for_90pct_power']} (target +{pwr['target_effect']}/100)",
        "",
        "## Notes",
        "",
        *[f"- {n}" for n in go["notes"]],
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #220 paired statistical analyzer.")
    parser.add_argument("--protocol", default=str(BENCHMARK_ROOT / "protocol.json"))
    parser.add_argument("--rubric", default=str(BENCHMARK_ROOT / "rubric" / "rubric.json"))
    parser.add_argument("--trial-dir", required=True)
    parser.add_argument("--eval-dir", required=True)
    parser.add_argument("--reviews-dir", default=None)
    parser.add_argument("--out", required=True)
    parser.add_argument("--bootstrap-resamples", type=int, default=None)
    args = parser.parse_args(argv)

    protocol = load_json(Path(args.protocol))
    rubric = load_json(Path(args.rubric))
    trial_dir = Path(args.trial_dir)
    eval_dir = Path(args.eval_dir)

    records = [load_json(p) for p in sorted((trial_dir / "records").glob("*.json"))]
    evals = [load_json(p) for p in sorted((eval_dir / "evaluations").glob("*.json"))]
    unblinding = load_json(eval_dir / "private_unblinding_key.json")
    reviews: list[dict[str, Any]] = []
    if args.reviews_dir and Path(args.reviews_dir).is_dir():
        reviews = [load_json(p) for p in sorted(Path(args.reviews_dir).glob("*.json"))]

    summary = analyze_experiment(
        protocol=protocol,
        rubric=rubric,
        run_records=records,
        evaluations=evals,
        review_forms=reviews,
        unblinding_key=unblinding,
        bootstrap_resamples=args.bootstrap_resamples,
    )
    out_dir = Path(args.out)
    atomic_write_json(out_dir / "analysis_summary.json", summary)
    (out_dir / "analysis_report.md").write_text(render_markdown_report(summary), encoding="utf-8")
    print(json.dumps(summary["go_no_go"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
