"""Offline unit and integration tests for the Issue #220 agentic design benchmark."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCH_DIR = REPO_ROOT / "benchmarks" / "agentic-design"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import analyze as bench_analyze
import common as bench_common
import evaluate as bench_eval
import run as bench_run
from adapters.claude_code import ClaudeCodeAdapter, parse_claude_stream_json
from adapters.codex_cli import CodexCliAdapter, parse_codex_jsonl
from adapters.desktop_preview import MockCaptureAdapter
from adapters.mock import MockAgentAdapter


@pytest.fixture(autouse=True)
def _fast_env_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid spawning 7 CLI --version subprocesses inside every offline unit test."""
    stub = {"collected_at_utc": "2026-12-09T00:00:00Z", "os": "test", "machine": "x86_64", "python": "3.12.0", "tools": {}}
    monkeypatch.setattr(bench_run, "collect_environment_inventory", lambda: stub)


# ---------------------------------------------------------------------------
# 1. Protocol, rubric, corpus, prompt parity, and standalone independence
# ---------------------------------------------------------------------------


def test_benchmark_harness_does_not_import_vqs() -> None:
    """Harness must stay independent of VQS internals (Arm A runs without VQS)."""
    for py_file in BENCH_DIR.rglob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "import vqs" not in src, py_file
        assert "from vqs" not in src, py_file


def test_protocol_rubric_corpus_and_oracles_integrity() -> None:
    protocol = bench_common.load_json(BENCH_DIR / "protocol.json")
    rubric = bench_common.load_json(BENCH_DIR / "rubric" / "rubric.json")
    corpus = bench_common.load_json(BENCH_DIR / "tasks" / "pilot_corpus.json")
    oracles = bench_common.load_json(BENCH_DIR / "tasks" / "oracles" / "pilot_oracles.json")["oracles"]

    assert protocol["pinned_versions"]["vqs"] == "0.5.0"
    assert protocol["arms"]["A"]["vqs_exposed"] is False
    assert protocol["arms"]["B"]["intention_to_treat"] is True
    assert protocol["evaluation"]["never_use_vqs_scores_as_primary_judge"] is True

    # Rubric weights must sum cleanly to 100 and every dimension has 0-4 written anchors.
    weights = [d["weight"] for d in rubric["dimensions"]]
    assert sum(weights) == 100
    for dim in rubric["dimensions"]:
        assert set(dim["anchors"].keys()) == {"0", "1", "2", "3", "4"}
        assert all(isinstance(v, str) and len(v) >= 20 for v in dim["anchors"].values())

    # Pilot corpus has 10 tasks: exactly 2 per category A-E, each with a separate oracle.
    tasks = corpus["tasks"]
    assert len(tasks) == 10
    cat_counts: dict[str, int] = {}
    for task in tasks:
        cat_counts[task["category"]] = cat_counts.get(task["category"], 0) + 1
        assert task["task_id"] in oracles
        if task["availability"] == "in_repo_ready":
            pbip = REPO_ROOT / task["pbip_relpath"]
            assert pbip.is_file()
            actual = bench_common.hash_pbip_project(pbip)
            assert actual["combined_source_sha256"] == task["hashes"]["combined_source_sha256"]
    assert cat_counts == {"A": 2, "B": 2, "C": 2, "D": 2, "E": 2}


def test_prompts_are_byte_identical_except_capability_block_and_hide_oracles() -> None:
    corpus = bench_common.load_json(BENCH_DIR / "tasks" / "pilot_corpus.json")
    task = next(t for t in corpus["tasks"] if t["task_id"] == "pilot-D1")
    pbip = Path("Contoso Retail.pbip")
    pa = bench_run.build_arm_prompt(task, arm="A", pbip_path=pbip)
    pb = bench_run.build_arm_prompt(task, arm="B", pbip_path=pbip)

    assert pa["common_brief_sha256"] == pb["common_brief_sha256"]
    assert pa["prompt_sha256"] != pb["prompt_sha256"]
    assert "vqs" not in pa["prompt"].lower()
    assert "vqs" in pb["prompt"].lower()
    # Oracle numeric expectation must never leak into agent prompts.
    assert "6820497" not in pa["prompt"] and "6820497" not in pb["prompt"]


def test_counterbalanced_randomization_is_reproducible_and_balanced() -> None:
    tids = [f"t{i}" for i in range(10)]
    s1 = bench_common.assign_pair_orders(tids, seed=42, repetitions=2)
    s2 = bench_common.assign_pair_orders(tids, seed=42, repetitions=2)
    s3 = bench_common.assign_pair_orders(tids, seed=99, repetitions=2)

    assert s1 == s2
    assert s1 != s3
    assert len(s1) == 20
    for rep in (1, 2):
        rep_orders = [tuple(e["arm_order"]) for e in s1 if e["repetition"] == rep]
        assert rep_orders.count(("A", "B")) == 5
        assert rep_orders.count(("B", "A")) == 5


def test_malformed_json_and_path_sanitization_fail_closed(tmp_path: Path) -> None:
    bad = tmp_path / "broken.json"
    bad.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(bench_common.BenchmarkDataError):
        bench_common.load_json(bad)

    dirty = r"Failed at C:\Users\alice\secret\report.pbip with key sk-ant-api03-abcdef1234567890"
    clean = bench_common.sanitize_text(dirty)
    assert "alice" not in clean and "sk-ant-" not in clean
    assert "<REDACTED_PATH>" in clean and "<REDACTED_SECRET>" in clean


# ---------------------------------------------------------------------------
# 2. Thin CLI adapters (isolation flags + exact token parsers)
# ---------------------------------------------------------------------------


def test_claude_and_codex_adapters_isolate_arm_a_and_parse_usage(tmp_path: Path) -> None:
    claude = ClaudeCodeAdapter()
    cmd_a = claude.build_command(arm="A", model="claude-opus-5-5", reasoning_effort="xhigh", max_cost_usd=4.0)
    cmd_b = claude.build_command(arm="B", model="claude-opus-5-5", reasoning_effort="xhigh", max_cost_usd=4.0)
    assert "--strict-mcp-config" in cmd_a and "--setting-sources" in cmd_a and "--disable-slash-commands" in cmd_a
    assert "vqs" not in " ".join(cmd_a).lower()
    assert "vqs.mcp" in " ".join(cmd_b)

    stream = "\n".join(
        [
            json.dumps({"type": "system", "model": "claude-opus-5-5", "apiKeySource": "none"}),
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "model": "claude-opus-5-5",
                        "content": [{"type": "tool_use", "name": "mcp__vqs__vqs_check", "input": {}}],
                    },
                }
            ),
            json.dumps(
                {
                    "type": "result",
                    "result": "Done",
                    "total_cost_usd": 0.42,
                    "num_turns": 3,
                    "subagent_stats": {"spawned": 0},
                    "modelUsage": {"claude-opus-5-5": {"canonicalModel": "claude-opus-5-5", "costBasis": "list", "thinkingTokens": 120}},
                    "usage": {
                        "input_tokens": 1000,
                        "output_tokens": 500,
                        "output_tokens_details": {"thinking_tokens": 120},
                        "cache_read_input_tokens": 200,
                        "cache_creation_input_tokens": 50,
                    },
                }
            ),
        ]
    )
    parsed_c = parse_claude_stream_json(stream)
    assert parsed_c["model_id"] == "claude-opus-5-5"
    assert parsed_c["vqs_calls"] == 1
    assert parsed_c["input_tokens"] == 1250
    assert parsed_c["output_tokens"] == 500
    assert parsed_c["reasoning_tokens"] == 120
    assert parsed_c["total_tokens"] == 1750
    assert parsed_c["cost_usd"] == 0.42
    assert parsed_c["provenance"] == "provider_exact_subscription_list_cost"

    codex = CodexCliAdapter()
    xcmd_a = codex.build_command(arm="A", workspace_dir=tmp_path, model="gpt-5", reasoning_effort="high")
    xcmd_b = codex.build_command(arm="B", workspace_dir=tmp_path, model="gpt-5", reasoning_effort="high")
    assert "--ephemeral" in xcmd_a and "--ignore-user-config" in xcmd_a and "--ignore-rules" in xcmd_a
    assert "vqs" not in " ".join(xcmd_a).lower()
    assert "vqs.mcp" in " ".join(xcmd_b)

    jsonl = "\n".join(
        [
            json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "vqs check"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 800, "output_tokens": 200, "cached_input_tokens": 100}}),
        ]
    )
    parsed_x = parse_codex_jsonl(jsonl)
    assert parsed_x["vqs_calls"] == 1
    assert parsed_x["total_tokens"] == 1000
    assert parsed_x["cached_tokens"] == 100


# ---------------------------------------------------------------------------
# 3. Paired runner: mock A/B smoke pair, checkpoints, resume, ITT, retries
# ---------------------------------------------------------------------------


def test_paired_smoke_run_checkpoints_resume_and_itt(tmp_path: Path) -> None:
    trial_dir = tmp_path / "trial"
    eval_dir = tmp_path / "eval"
    summary = bench_run.run_trial(
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        protocol_path=BENCH_DIR / "protocol.json",
        out_dir=trial_dir,
        adapter=MockAgentAdapter(mode_by_arm={"A": "normal", "B": "b_declines_vqs"}),
        capture_adapter=MockCaptureAdapter(),
        task_ids=["pilot-D1"],
        seed=20261209,
        repetitions=1,
        model="mock-frontier-v1",
        reasoning_effort="high",
    )
    assert summary["pair_count"] == 1
    assert summary["completed_runs"] == 2
    assert summary["all_originals_unchanged"] is True

    rec_a = bench_common.load_json(trial_dir / "records" / "pilot-D1-r01-A.json")
    rec_b = bench_common.load_json(trial_dir / "records" / "pilot-D1-r01-B.json")
    # Fresh isolated workspaces and intention-to-treat non-adoption on Arm B
    assert rec_a["final_workspace_relpath"] != rec_b["final_workspace_relpath"]
    assert rec_a["vqs_adopted"] is False and rec_b["vqs_adopted"] is False
    assert [c["fraction"] for c in rec_a["checkpoints"]] == [0.25, 0.5, 0.75, 1.0]

    # Resume must NOT re-run already-completed runs.
    class _ForbiddenRerunAdapter(MockAgentAdapter):
        def run_arm(self, **kwargs: Any) -> Any:
            raise AssertionError("resume must not re-run completed runs")

    resumed = bench_run.run_trial(
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        protocol_path=BENCH_DIR / "protocol.json",
        out_dir=trial_dir,
        adapter=_ForbiddenRerunAdapter(),
        task_ids=["pilot-D1"],
        seed=20261209,
        repetitions=1,
        resume=True,
    )
    assert resumed["completed_runs"] == 2

    # Independent evaluation + blind packets on the completed smoke pair
    ev_summary = bench_eval.evaluate_trial(
        trial_dir=trial_dir,
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        oracles_path=BENCH_DIR / "tasks" / "oracles" / "pilot_oracles.json",
        out_dir=eval_dir,
        run_authoring_cli=False,  # tested separately below when CLI is available
    )
    assert ev_summary["qualified_count"] == 2
    assert ev_summary["packet_count"] == 1
    ev_a = bench_common.load_json(eval_dir / "evaluations" / "pilot-D1-r01-A.json")
    # Unattached live DAX check MUST stay NOT_RUN, never falsely PASS.
    assert ev_a["checks"]["dax_numeric_scenarios"]["status"] == "NOT_RUN"


def test_infra_retry_retains_costs_and_design_failure_never_retries(tmp_path: Path) -> None:
    # Arm A has 1 transient infra error -> retried once and succeeds; Arm B has design failure -> NOT retried.
    trial_dir = tmp_path / "trial_retry"
    bench_run.run_trial(
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        protocol_path=BENCH_DIR / "protocol.json",
        out_dir=trial_dir,
        adapter=MockAgentAdapter(mode_by_arm={"A": "infra_flake_once", "B": "design_failure"}),
        task_ids=["pilot-D1"],
        seed=7,
    )
    rec_a = bench_common.load_json(trial_dir / "records" / "pilot-D1-r01-A.json")
    rec_b = bench_common.load_json(trial_dir / "records" / "pilot-D1-r01-B.json")
    assert rec_a["agent_status"] == "completed"
    assert rec_a["attempt_count"] == 2 and rec_a["infra_retries_used"] == 1
    # Summed tokens and cost across failed + succeeded attempt: 450 + 4300 = 4750, 0.01 + 0.08 = 0.09
    assert rec_a["usage"]["total_tokens"] == 4750
    assert rec_a["usage"]["cost_usd"] == pytest.approx(0.09)

    assert rec_b["agent_status"] == "agent_error"
    assert rec_b["failure_classification"] == "design_or_execution_failure"
    assert rec_b["attempt_count"] == 1 and rec_b["infra_retries_used"] == 0


def test_opaque_harness_preserves_nullable_tokens(tmp_path: Path) -> None:
    trial_dir = tmp_path / "trial_opaque"
    bench_run.run_trial(
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        protocol_path=BENCH_DIR / "protocol.json",
        out_dir=trial_dir,
        adapter=MockAgentAdapter(mode="opaque_harness"),
        task_ids=["pilot-D1"],
        seed=11,
    )
    rec = bench_common.load_json(trial_dir / "records" / "pilot-D1-r01-A.json")
    assert rec["usage"]["total_tokens"] is None
    assert rec["usage"]["cost_usd"] is None
    assert rec["usage"]["provenance"] == "unavailable_opaque_harness"


# ---------------------------------------------------------------------------
# 4. Deliberately broken artifacts (negative controls) & blind packet leaks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_mode,expected_failed_gate",
    [
        ("broken_pbir", "pbir_json_parseable"),
        ("delete_protected", "protected_visuals_preserved"),
        ("tamper_model", "semantic_model_preserved"),
        ("timeout", "agent_completed"),
    ],
)
def test_deliberately_broken_artifacts_are_disqualified(
    tmp_path: Path, bad_mode: str, expected_failed_gate: str
) -> None:
    trial_dir = tmp_path / f"trial_{bad_mode}"
    eval_dir = tmp_path / f"eval_{bad_mode}"
    bench_run.run_trial(
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        protocol_path=BENCH_DIR / "protocol.json",
        out_dir=trial_dir,
        adapter=MockAgentAdapter(mode_by_arm={"A": "normal", "B": bad_mode}),
        task_ids=["pilot-D1"],
        seed=13,
    )
    bench_eval.evaluate_trial(
        trial_dir=trial_dir,
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        oracles_path=BENCH_DIR / "tasks" / "oracles" / "pilot_oracles.json",
        out_dir=eval_dir,
        run_authoring_cli=False,
    )
    ev_a = bench_common.load_json(eval_dir / "evaluations" / "pilot-D1-r01-A.json")
    ev_b = bench_common.load_json(eval_dir / "evaluations" / "pilot-D1-r01-B.json")
    assert ev_a["correctness_qualified"] is True
    assert ev_b["correctness_qualified"] is False
    assert expected_failed_gate in ev_b["failed_gates"]


def test_category_e_protected_unchanged_page_catches_unauthorized_churn(tmp_path: Path) -> None:
    trial_dir = tmp_path / "trial_e1"
    bench_run.run_trial(
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        protocol_path=BENCH_DIR / "protocol.json",
        out_dir=trial_dir,
        adapter=MockAgentAdapter(mode="normal"),
        task_ids=["pilot-E1"],
        seed=19,
    )
    # Tamper with an untouched protected page (Products_brands) on Arm B after run
    rec_b = bench_common.load_json(trial_dir / "records" / "pilot-E1-r01-B.json")
    pbip_b = trial_dir / rec_b["final_workspace_relpath"]
    parts = bench_common.resolve_pbip_parts(pbip_b)
    assert parts["report_dir"] is not None
    pfile = parts["report_dir"] / "definition" / "pages" / "Products_brands" / "page.json"
    pfile.write_text(pfile.read_text(encoding="utf-8") + " ", encoding="utf-8")

    oracles = bench_common.load_json(BENCH_DIR / "tasks" / "oracles" / "pilot_oracles.json")["oracles"]
    ev_b = bench_eval.evaluate_run_record(
        rec_b, oracle=oracles["pilot-E1"], trial_dir=trial_dir, run_authoring_cli=False
    )
    assert ev_b["correctness_qualified"] is False
    assert "protected_unchanged_pages" in ev_b["failed_gates"]


def test_live_dax_oracle_passes_within_tol_and_fails_outside_tol(tmp_path: Path) -> None:
    trial_dir = tmp_path / "trial_dax"
    bench_run.run_trial(
        corpus_path=BENCH_DIR / "tasks" / "pilot_corpus.json",
        protocol_path=BENCH_DIR / "protocol.json",
        out_dir=trial_dir,
        adapter=MockAgentAdapter(mode="normal"),
        task_ids=["pilot-D1"],
        seed=23,
    )
    rec = bench_common.load_json(trial_dir / "records" / "pilot-D1-r01-A.json")
    oracle = bench_common.load_json(BENCH_DIR / "tasks" / "oracles" / "pilot_oracles.json")["oracles"]["pilot-D1"]

    ev_pass = bench_eval.evaluate_run_record(
        rec,
        oracle=oracle,
        trial_dir=trial_dir,
        run_authoring_cli=False,
        live_dax_results={"contoso_verified_default_kpis": {"Reporting Year Sales": 6820497.0, "Reporting Year GM %": 0.339}},
    )
    assert ev_pass["checks"]["dax_numeric_scenarios"]["status"] == "PASS"

    ev_fail = bench_eval.evaluate_run_record(
        rec,
        oracle=oracle,
        trial_dir=trial_dir,
        run_authoring_cli=False,
        live_dax_results={"contoso_verified_default_kpis": {"Reporting Year Sales": 5000000.0, "Reporting Year GM %": 0.339}},
    )
    assert ev_fail["checks"]["dax_numeric_scenarios"]["status"] == "FAIL"
    assert ev_fail["correctness_qualified"] is False


@pytest.mark.parametrize(
    "bad_packet",
    [
        {"packet_id": "pkt-1", "arm": "B"},
        {"packet_id": "pkt-1", "brief": {"design_intent": "Generated by VQS tool"}},
        {"packet_id": "pkt-1", "brief": {"design_intent": "Compare arm_a vs arm_b"}},
        {"packet_id": "pkt-1", "brief": {"design_intent": r"Open C:\Users\alice\report.pbip"}},
        {"packet_id": "pkt-1", "brief": {"design_intent": "token sk-ant-secret1234567890"}},
        {"packet_id": "pkt-1", "vqs_adopted": True},
        {"packet_id": "pkt-1", "brief": {"design_intent": "Checked with vqs_check first"}},
    ],
)
def test_blind_packet_leak_scanner_rejects_every_leak(bad_packet: dict[str, Any]) -> None:
    with pytest.raises(bench_eval.BlindPacketLeakError):
        bench_eval.verify_blind_packet(bad_packet)


# ---------------------------------------------------------------------------
# 5. Statistical analysis: known effects, non-inferiority, censoring, ICC, power
# ---------------------------------------------------------------------------


def _synthetic_dataset(
    *,
    n_tasks: int = 10,
    reps: int = 2,
    score_a_by_task: list[float],
    score_b_by_task: list[float],
    tok_a: int = 10000,
    tok_b: int = 10000,
    cost_a: float = 1.0,
    cost_b: float = 1.0,
    wall_a: float = 100.0,
    wall_b: float = 100.0,
    disqualify_a_tasks: set[int] | None = None,
    disqualify_b_tasks: set[int] | None = None,
    reviewer_noise: float = 0.0,
    reviewer_type: str = "human",
) -> tuple[list[dict], list[dict], list[dict], dict]:
    rubric = bench_common.load_json(BENCH_DIR / "rubric" / "rubric.json")
    cats = ["A", "B", "C", "D", "E"]
    records, evals, reviews = [], [], []
    packets: dict[str, Any] = {}
    disq_a = disqualify_a_tasks or set()
    disq_b = disqualify_b_tasks or set()

    def _ratings_for_score(target_100: float) -> dict[str, float]:
        r = max(0.0, min(4.0, (target_100 / 100.0) * 4.0))
        return {d["id"]: round(r, 4) for d in rubric["dimensions"]}

    for idx in range(n_tasks):
        tid = f"syn-{idx:02d}"
        cat = cats[idx % len(cats)]
        for rep in range(1, reps + 1):
            pair_id = f"{tid}-r{rep:02d}"
            pkt_id = f"pkt-{pair_id}"
            for arm, tok, cost, wall, disq in (
                ("A", tok_a, cost_a, wall_a, idx in disq_a),
                ("B", tok_b, cost_b, wall_b, idx in disq_b),
            ):
                rid = f"{pair_id}-{arm}"
                records.append(
                    {
                        "run_id": rid,
                        "pair_id": pair_id,
                        "task_id": tid,
                        "category": cat,
                        "arm": arm,
                        "repetition": rep,
                        "agent_status": "completed",
                        "failure_classification": None,
                        "vqs_adopted": arm == "B",
                        "wall_seconds_total": wall,
                        "usage": {"total_tokens": tok, "cost_usd": cost, "repair_attempts": 1},
                    }
                )
                evals.append(
                    {
                        "run_id": rid,
                        "pair_id": pair_id,
                        "task_id": tid,
                        "category": cat,
                        "arm": arm,
                        "repetition": rep,
                        "agent_status": "completed",
                        "correctness_qualified": not disq,
                        "failed_gates": ["pbir_json_parseable"] if disq else [],
                    }
                )
            packets[pkt_id] = {
                "pair_id": pair_id,
                "task_id": tid,
                "repetition": rep,
                "left": {"item_id": f"L-{pair_id}", "arm": "A", "run_id": f"{pair_id}-A"},
                "right": {"item_id": f"R-{pair_id}", "arm": "B", "run_id": f"{pair_id}-B"},
            }
            for r_idx, offset in enumerate((-reviewer_noise, 0.0, reviewer_noise), start=1):
                sa = score_a_by_task[idx] + offset
                sb = score_b_by_task[idx] + offset
                pref = "right" if sb > sa + 0.5 else ("left" if sa > sb + 0.5 else "tie")
                reviews.append(
                    {
                        "packet_id": pkt_id,
                        "task_id": tid,
                        "reviewer_pseudonym": f"rev-{r_idx}",
                        "reviewer_type": reviewer_type,
                        "left_ratings": _ratings_for_score(sa),
                        "right_ratings": _ratings_for_score(sb),
                        "preference": pref,
                    }
                )
    return records, evals, reviews, {"packets": packets}


def test_analysis_known_positive_quality_effect_cluster_resampling_and_report() -> None:
    protocol = bench_common.load_json(BENCH_DIR / "protocol.json")
    rubric = bench_common.load_json(BENCH_DIR / "rubric" / "rubric.json")
    scores_a = [70.0 + (i % 5) * 2.0 for i in range(10)]
    scores_b = [s + 10.0 for s in scores_a]
    records, evals, reviews, key = _synthetic_dataset(
        n_tasks=10, reps=2, score_a_by_task=scores_a, score_b_by_task=scores_b, reviewer_noise=1.0
    )
    res = bench_analyze.analyze_experiment(
        protocol=protocol,
        rubric=rubric,
        run_records=records,
        evaluations=evals,
        review_forms=reviews,
        unblinding_key=key,
        bootstrap_resamples=1000,
    )
    # 10 independent task clusters (NOT 20 pairs or 60 votes!)
    assert res["coverage"]["independent_tasks"] == 10
    assert res["coverage"]["complete_pairs"] == 20
    fa = res["paired_task_cluster_effects"]["failure_aware_design_score_delta"]
    assert fa["n_tasks"] == 10
    assert fa["mean"] == pytest.approx(10.0, abs=0.1)
    assert fa["ci_low"] >= 5.0
    assert res["go_no_go"]["classification"] == "positive_quality"
    assert res["blind_preference"]["b_win_rate_non_ties"] == 1.0
    assert res["inter_rater_agreement"]["icc_2_k"] > 0.95

    md = bench_analyze.render_markdown_report(res)
    assert "\u2014" not in md and "\u2013" not in md
    assert "positive_quality" in md


def test_analysis_non_inferiority_efficiency_vs_inconclusive_wide_ci() -> None:
    protocol = bench_common.load_json(BENCH_DIR / "protocol.json")
    rubric = bench_common.load_json(BENCH_DIR / "rubric" / "rubric.json")

    # Case 1: -30% tokens, tight quality parity (lb95 > -2.0) -> positive_efficiency
    scores_a = [82.0 + (i % 4) for i in range(10)]
    scores_b = [s + 0.5 for s in scores_a]
    r1, e1, v1, k1 = _synthetic_dataset(
        n_tasks=10, reps=1, score_a_by_task=scores_a, score_b_by_task=scores_b, tok_a=10000, tok_b=7000
    )
    out1 = bench_analyze.analyze_experiment(
        protocol=protocol, rubric=rubric, run_records=r1, evaluations=e1, review_forms=v1, unblinding_key=k1, bootstrap_resamples=1000
    )
    assert out1["go_no_go"]["quality_non_inferior"] is True
    assert out1["go_no_go"]["classification"] == "positive_efficiency"

    # Case 2: -30% tokens, mean quality delta 0.0 BUT huge variance (+/-12) -> lb95 < -2.0 -> inconclusive!
    scores_b_noisy = [scores_a[i] + (12.0 if i % 2 == 0 else -12.0) for i in range(10)]
    r2, e2, v2, k2 = _synthetic_dataset(
        n_tasks=10, reps=1, score_a_by_task=scores_a, score_b_by_task=scores_b_noisy, tok_a=10000, tok_b=7000
    )
    out2 = bench_analyze.analyze_experiment(
        protocol=protocol, rubric=rubric, run_records=r2, evaluations=e2, review_forms=v2, unblinding_key=k2, bootstrap_resamples=1000
    )
    assert out2["go_no_go"]["quality_non_inferior"] is False
    assert out2["go_no_go"]["classification"] == "inconclusive"


def test_analysis_failure_aware_censored_costs_missing_pairs_and_duplicates() -> None:
    protocol = bench_common.load_json(BENCH_DIR / "protocol.json")
    rubric = bench_common.load_json(BENCH_DIR / "rubric" / "rubric.json")

    # Arm A has 2 disqualified tasks (scored 0 failure-aware) and never reaches 85; Arm B reaches 85 on half.
    scores_a = [78.0] * 10
    scores_b = [88.0 if i < 5 else 80.0 for i in range(10)]
    records, evals, reviews, key = _synthetic_dataset(
        n_tasks=10,
        reps=1,
        score_a_by_task=scores_a,
        score_b_by_task=scores_b,
        cost_a=1.0,
        cost_b=1.0,
        disqualify_a_tasks={0, 1},
    )
    # Remove 1 arm on task 9 to test incomplete-pair tracking without silent failure
    records_inc = [r for r in records if r["run_id"] != "syn-09-r01-B"]
    res = bench_analyze.analyze_experiment(
        protocol=protocol,
        rubric=rubric,
        run_records=records_inc,
        evaluations=evals,
        review_forms=reviews,
        unblinding_key=key,
        bootstrap_resamples=500,
    )
    assert res["coverage"]["incomplete_pairs"] == ["syn-09-r01"]
    assert res["arms"]["A"]["correctness_disqualifications"] == 2
    assert res["arms"]["A"]["mean_failure_aware_score"] < res["arms"]["A"]["mean_raw_design_score"]
    # Censored equal-quality reach accounting (zero division guarded when A reaches 0 times)
    eq_a = res["equal_quality_censored"]["A"]
    eq_b = res["equal_quality_censored"]["B"]
    assert eq_a["reached_count"] == 0 and eq_a["censored_count"] == 9
    assert eq_a["total_arm_cost_per_target_reached_usd"] is None
    assert eq_b["reached_count"] == 5 and eq_b["censored_count"] == 4
    # Total Arm B spend across all 9 complete-pair runs ($9) / 5 reached = $1.80 per target reached
    assert eq_b["total_arm_cost_per_target_reached_usd"] == pytest.approx(1.8)
    assert res["pilot_power_estimate"]["tasks_for_80pct_power"] is not None

    # Duplicate run record must fail closed.
    with pytest.raises(bench_common.BenchmarkDataError, match="duplicate"):
        bench_analyze.analyze_experiment(
            protocol=protocol,
            rubric=rubric,
            run_records=records + [records[0]],
            evaluations=evals,
            review_forms=reviews,
            unblinding_key=key,
            bootstrap_resamples=100,
        )


def test_claude_stream_parser_recovers_partial_timeout_usage_and_bytes() -> None:
    """When wall cap kills Claude Code before a result frame, recover deduplicated turn usage."""
    partial_stream = "\n".join(
        [
            json.dumps({"type": "system", "model": "claude-opus-5-5", "apiKeySource": "none"}),
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": "msg_1",
                        "model": "claude-opus-5-5",
                        "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "vqs xray r.pbip"}}],
                        "usage": {
                            "input_tokens": 100,
                            "output_tokens": 50,
                            "cache_read_input_tokens": 200,
                            "cache_creation_input_tokens": 25,
                            "output_tokens_details": {"thinking_tokens": 10},
                        },
                    },
                }
            ),
            # Duplicate message id with updated final usage snapshot must replace, not double-count.
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": "msg_1",
                        "model": "claude-opus-5-5",
                        "content": [],
                        "usage": {
                            "input_tokens": 100,
                            "output_tokens": 80,
                            "cache_read_input_tokens": 200,
                            "cache_creation_input_tokens": 25,
                            "output_tokens_details": {"thinking_tokens": 20},
                        },
                    },
                }
            ),
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": "msg_2",
                        "model": "claude-opus-5-5",
                        "content": [],
                        "usage": {
                            "input_tokens": 50,
                            "output_tokens": 40,
                            "cache_read_input_tokens": 300,
                            "cache_creation_input_tokens": 0,
                            "output_tokens_details": {"thinking_tokens": 15},
                        },
                    },
                }
            ),
        ]
    ).encode("utf-8")

    parsed = parse_claude_stream_json(partial_stream)
    assert parsed["provenance"] == "provider_partial_timeout_stream"
    assert parsed["vqs_calls"] == 1
    assert parsed["uncached_input_tokens"] == 150
    assert parsed["cached_tokens"] == 525
    assert parsed["input_tokens"] == 675
    assert parsed["output_tokens"] == 120
    assert parsed["total_tokens"] == 795
    assert parsed["reasoning_tokens"] == 35
    assert parsed["num_turns"] == 2
    assert parsed["cost_usd"] is None


def test_northwind_ops_synthetic_fixture_and_render_only_scorer(tmp_path: Path) -> None:
    """Synthetic unseen 8-page Northwind Ops fixture builds cleanly and scores render-only checks."""
    from fixtures.generate_northwind_ops import (
        EDITABLE_PAGES,
        PROTECTED_PAGES,
        generate_northwind_ops,
        score_render_only_defects,
    )

    seeded_dir = tmp_path / "seeded"
    pbip_seeded = generate_northwind_ops(seeded_dir, include_render_only_defects=True)
    assert pbip_seeded.is_file()
    report_seeded = seeded_dir / "Northwind Ops.Report"
    pages_meta = json.loads((report_seeded / "definition" / "pages" / "pages.json").read_text(encoding="utf-8"))
    assert len(pages_meta["pageOrder"]) == len(EDITABLE_PAGES) + len(PROTECTED_PAGES) == 8
    for prot in PROTECTED_PAGES:
        assert prot in pages_meta["pageOrder"]

    seeded_score = score_render_only_defects(report_seeded)
    assert seeded_score["status"] == "ok"
    assert seeded_score["fixed_count"] == 0 and seeded_score["total"] == 5

    clean_dir = tmp_path / "clean"
    generate_northwind_ops(clean_dir, include_render_only_defects=False)
    clean_score = score_render_only_defects(clean_dir / "Northwind Ops.Report")
    assert clean_score["status"] == "ok"
    assert clean_score["fixed_count"] == 5 and clean_score["total"] == 5

    # Negative control: malformed visual JSON must block cleanly without crashing.
    bad_vis = clean_dir / "Northwind Ops.Report" / "definition" / "pages" / "03_Fleet_Capacity" / "visuals" / "p3_load" / "visual.json"
    bad_vis.write_text("{not-json", encoding="utf-8")
    blocked_score = score_render_only_defects(clean_dir / "Northwind Ops.Report")
    assert blocked_score["status"] == "blocked"
    assert blocked_score["fixed_count"] == 0
