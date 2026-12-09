"""Thin paired A/B benchmark runner for Issue #220.

Orchestrates matched A/B pairs with fresh isolated workspaces, counterbalanced
randomized execution order, byte-for-byte shared task prompts, checkpoints,
standardized 1x infra retry, atomic per-run JSON persistence, and resume.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

BENCHMARK_DIR = Path(__file__).resolve().parent
if str(BENCHMARK_DIR) not in sys.path:
    sys.path.insert(0, str(BENCHMARK_DIR))

from adapters import AgentAdapter, AgentRunResult, CaptureAdapter, UsageAccounting
from adapters.claude_code import ClaudeCodeAdapter
from adapters.codex_cli import CodexCliAdapter
from adapters.desktop_preview import (
    DesktopBridgeCaptureAdapter,
    MockCaptureAdapter,
)
from adapters.mock import MockAgentAdapter
from common import (
    BENCHMARK_ROOT,
    REPO_ROOT,
    BenchmarkDataError,
    assign_pair_orders,
    atomic_write_json,
    collect_environment_inventory,
    hash_pbip_project,
    load_json,
    resolve_pbip_parts,
    sanitize_payload,
    sanitize_text,
    sha256_text,
    utc_now_iso,
)

TERMINAL_STATUSES = {"completed", "agent_error", "timeout", "budget_exceeded"}


def build_arm_prompt(
    task: dict[str, Any],
    *,
    arm: str,
    pbip_path: Path,
    prompts_dir: Path = BENCHMARK_ROOT / "prompts",
) -> dict[str, str]:
    """Render identical task prompt with only treatment-specific capability onboarding."""
    if arm not in ("A", "B"):
        raise BenchmarkDataError(f"unsupported arm: {arm}")
    template = (prompts_dir / "task_template.md").read_text(encoding="utf-8")
    cap_file = "arm_a_baseline.md" if arm == "A" else "arm_b_vqs.md"
    capability_block = (prompts_dir / cap_file).read_text(encoding="utf-8").strip()

    questions = "\n".join(f"- {q}" for q in task.get("user_questions", []))
    protected = "\n".join(
        f"- {item}"
        for item in (
            list(task.get("protected_semantics", [])) + list(task.get("protected_regions", []))
        )
    )
    budget = task.get("budget") or {}
    common_fields = {
        "task_id": task["task_id"],
        "category": f"{task['category']} ({task.get('category_name', '')})",
        "domain": task.get("domain", ""),
        "pbip_path": pbip_path.name,
        "wall_seconds": int(budget.get("wall_seconds", 1200)),
        "max_cost_usd": float(budget.get("max_cost_usd", 6.0)),
        "audience": task.get("audience", ""),
        "business_questions": questions or "- Answer the stated brief accurately.",
        "design_intent": task.get("design_intent", ""),
        "protected_constraints": protected or "- Preserve semantic correctness.",
        "allowed_modifications": task.get("allowed_modifications", ""),
        "required_pages": ", ".join(task.get("required_pages", [])),
        "expected_deliverable": task.get("expected_deliverable", ""),
    }
    common_rendered = template.format(**common_fields, capability_block="<CAPABILITY_SLOT>")
    full_prompt = template.format(**common_fields, capability_block=capability_block)
    return {
        "prompt": full_prompt,
        "prompt_sha256": sha256_text(full_prompt),
        "common_brief_sha256": sha256_text(common_rendered),
        "capability_block_sha256": sha256_text(capability_block),
    }


def _fs_path(path: Path) -> Path:
    """Use Windows extended-length prefix for deeply nested PBIR paths (>240 chars)."""
    resolved = path.resolve()
    text = str(resolved)
    if sys.platform == "win32" and len(text) >= 240 and not text.startswith("\\\\?\\"):
        return Path("\\\\?\\" + text)
    return resolved


def stage_fresh_workspace(source_pbip: Path, workspace_dir: Path) -> Path:
    """Copy a disposable PBIP project into an isolated workspace directory."""
    parts = resolve_pbip_parts(source_pbip)
    pbip_file = parts["pbip_file"]
    report_dir = parts["report_dir"]
    model_dir = parts["model_dir"]
    assert pbip_file is not None and report_dir is not None

    ws_fs = _fs_path(workspace_dir)
    if ws_fs.exists():
        shutil.rmtree(ws_fs)
    ws_fs.mkdir(parents=True, exist_ok=True)

    dst_pbip = workspace_dir / pbip_file.name
    shutil.copy2(_fs_path(pbip_file), _fs_path(dst_pbip))
    shutil.copytree(_fs_path(report_dir), _fs_path(workspace_dir / report_dir.name))
    if model_dir is not None and model_dir.is_dir():
        shutil.copytree(_fs_path(model_dir), _fs_path(workspace_dir / model_dir.name))
    return dst_pbip


def _snapshot_checkpoint(pbip_path: Path, checkpoint_dir: Path, fraction: float) -> dict[str, Any]:
    snap_dir = checkpoint_dir / f"{round(fraction * 100):03d}"
    staged = stage_fresh_workspace(pbip_path, snap_dir)
    try:
        hashes = hash_pbip_project(staged)
        parse_ok = True
        err = None
    except BenchmarkDataError as exc:
        hashes = None
        parse_ok = False
        err = sanitize_text(str(exc))
    return {
        "fraction": fraction,
        "captured_at_utc": utc_now_iso(),
        "snapshot_relpath": snap_dir.name,
        "parse_ok": parse_ok,
        "hashes": hashes,
        "error": err,
    }


def _classify_failure(status: str) -> str | None:
    if status == "completed":
        return None
    if status == "infra_error":
        return "infrastructure_failure"
    if status in ("agent_error", "timeout", "budget_exceeded"):
        return "design_or_execution_failure"
    return "unknown_failure"


def _aggregate_usage(attempts: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum token/cost accounting across attempts (preserving None when opaque)."""
    sum_int_fields = (
        "input_tokens",
        "output_tokens",
        "reasoning_tokens",
        "vision_tokens",
        "cached_tokens",
        "total_tokens",
    )
    out: dict[str, Any] = {}
    for key in sum_int_fields:
        vals = [a["usage"].get(key) for a in attempts if a["usage"].get(key) is not None]
        out[key] = sum(vals) if vals and len(vals) == len(attempts) else None

    costs = [a["usage"].get("cost_usd") for a in attempts if a["usage"].get("cost_usd") is not None]
    out["cost_usd"] = round(sum(costs), 6) if costs and len(costs) == len(attempts) else None
    out["currency"] = "USD"
    provenances = sorted({str(a["usage"].get("provenance", "unavailable")) for a in attempts})
    out["provenance"] = provenances[0] if len(provenances) == 1 else "mixed:" + ",".join(provenances)
    out["vqs_calls"] = sum(int(a["usage"].get("vqs_calls", 0) or 0) for a in attempts)
    out["capture_calls"] = sum(int(a["usage"].get("capture_calls", 0) or 0) for a in attempts)
    out["repair_attempts"] = sum(int(a["usage"].get("repair_attempts", 0) or 0) for a in attempts)
    out["reversions"] = sum(int(a["usage"].get("reversions", 0) or 0) for a in attempts)
    out["desktop_launches"] = sum(int(a["usage"].get("desktop_launches", 0) or 0) for a in attempts)
    out["reloads"] = sum(int(a["usage"].get("reloads", 0) or 0) for a in attempts)
    out["screenshots_captured"] = sum(
        int(a["usage"].get("screenshots_captured", 0) or 0) for a in attempts
    )
    out["screenshot_bytes"] = sum(int(a["usage"].get("screenshot_bytes", 0) or 0) for a in attempts)
    tool_totals: dict[str, int] = {}
    for a in attempts:
        for tname, count in (a["usage"].get("tool_calls_by_type") or {}).items():
            tool_totals[tname] = tool_totals.get(tname, 0) + int(count)
    out["tool_calls_by_type"] = tool_totals
    return out


def execute_single_run(
    *,
    protocol: dict[str, Any],
    trial_id: str,
    task: dict[str, Any],
    pair_entry: dict[str, Any],
    arm: str,
    adapter: AgentAdapter,
    capture_adapter: CaptureAdapter | None,
    trial_dir: Path,
    repo_root: Path,
    model: str | None,
    reasoning_effort: str | None,
    environment: dict[str, Any],
    resume: bool = True,
) -> dict[str, Any]:
    """Run one isolated arm execution with atomic persistence and 1x infra retry."""
    run_id = f"{pair_entry['pair_id']}-{arm}"
    record_path = trial_dir / "records" / f"{run_id}.json"

    if resume and record_path.is_file():
        existing = load_json(record_path)
        if isinstance(existing, dict) and existing.get("agent_status") in TERMINAL_STATUSES:
            existing["resumed_without_rerun"] = True
            return existing

    pbip_rel = task.get("pbip_relpath")
    if not pbip_rel:
        raise BenchmarkDataError(
            f"task {task['task_id']} has no pbip_relpath (availability={task.get('availability')})"
        )
    source_pbip = (repo_root / pbip_rel).resolve()
    pre_original_hashes = hash_pbip_project(source_pbip)

    budget = task.get("budget") or {}
    wall_cap = int(budget.get("wall_seconds", protocol["budgets"]["default_wall_seconds"]))
    cost_cap = float(budget.get("max_cost_usd", protocol["budgets"]["default_max_cost_usd"]))
    max_infra_retries = int(protocol["budgets"]["infra_retry_policy"]["max_infra_retries"])

    run_dir = trial_dir / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    started_at = utc_now_iso()

    attempts: list[dict[str, Any]] = []
    final_pbip: Path | None = None
    final_checkpoints: list[dict[str, Any]] = []
    prompt_info: dict[str, str] = {}

    for attempt_idx in range(1, max_infra_retries + 2):
        attempt_ws = run_dir / f"ws-{attempt_idx}"
        staged_pbip = stage_fresh_workspace(source_pbip, attempt_ws)
        prompt_info = build_arm_prompt(task, arm=arm, pbip_path=staged_pbip)
        cp_dir = run_dir / f"cp-{attempt_idx}"
        checkpoints: list[dict[str, Any]] = []

        def _on_cp(
            frac: float,
            *,
            _pbip: Path = staged_pbip,
            _cpd: Path = cp_dir,
            _cps: list[dict[str, Any]] = checkpoints,
        ) -> None:
            _cps.append(_snapshot_checkpoint(_pbip, _cpd, frac))

        attempt_started = utc_now_iso()
        try:
            res = adapter.run_arm(
                arm=arm,
                prompt=prompt_info["prompt"],
                workspace_dir=attempt_ws,
                pbip_path=staged_pbip,
                model=model,
                reasoning_effort=reasoning_effort,
                wall_seconds_cap=wall_cap,
                max_cost_usd=cost_cap,
                checkpoint_cb=_on_cp,
                attempt_index=attempt_idx,
            )
        except Exception as exc:  # noqa: BLE001 - always persist failure record
            res = AgentRunResult(
                status="infra_error",
                stop_reason="unhandled_adapter_exception",
                model_id_reported=model,
                provider_reported=adapter.name,
                wall_seconds=0.0,
                vqs_adopted=False,
                usage=UsageAccounting(provenance="unavailable"),
                events=[{"type": "exception", "message": sanitize_text(str(exc))}],
                error=sanitize_text(f"{type(exc).__name__}: {exc}"),
            )

        attempt_finished = utc_now_iso()
        attempts.append(
            {
                "attempt_index": attempt_idx,
                "started_at_utc": attempt_started,
                "finished_at_utc": attempt_finished,
                "status": res.status,
                "stop_reason": res.stop_reason,
                "wall_seconds": res.wall_seconds,
                "vqs_adopted": bool(res.vqs_adopted),
                "model_id_reported": res.model_id_reported,
                "provider_reported": res.provider_reported,
                "usage": res.usage.to_dict(),
                "error": sanitize_text(res.error) if res.error else None,
                "final_message": sanitize_text(res.final_message),
                "events": sanitize_payload(res.events),
            }
        )
        final_pbip = staged_pbip
        final_checkpoints = checkpoints

        # Persist incrementally after every attempt so crashes never lose cost/attempt data.
        atomic_write_json(
            run_dir / f"attempt-{attempt_idx}.json",
            attempts[-1],
        )
        # Standardized retry policy: retry ONLY externally classified infra errors, never design failures.
        if res.status != "infra_error":
            break

    last_attempt = attempts[-1]
    post_original_hashes = hash_pbip_project(source_pbip)
    original_unchanged = pre_original_hashes == post_original_hashes

    final_hashes: dict[str, str | None] | None = None
    final_parse_error: str | None = None
    if final_pbip is not None and final_pbip.is_file():
        try:
            final_hashes = hash_pbip_project(final_pbip)
        except BenchmarkDataError as exc:
            final_parse_error = sanitize_text(str(exc))

    capture_result: dict[str, Any] | None = None
    if capture_adapter is not None and final_pbip is not None and last_attempt["status"] == "completed":
        capture_result = capture_adapter.capture_pages(
            pbip_path=final_pbip,
            pages=list(task.get("required_pages", [])),
            out_dir=run_dir / "renders",
        )

    agg_usage = _aggregate_usage(attempts)
    total_wall = round(sum(float(a["wall_seconds"]) for a in attempts), 4)
    record: dict[str, Any] = {
        "schema": "vqs.agentic-design-run/1",
        "experiment_id": protocol["experiment_id"],
        "trial_id": trial_id,
        "run_id": run_id,
        "task_id": task["task_id"],
        "category": task["category"],
        "domain": task.get("domain"),
        "pair_id": pair_entry["pair_id"],
        "arm": arm,
        "arm_label": protocol["arms"][arm]["label"],
        "repetition": pair_entry["repetition"],
        "seed": pair_entry["seed"],
        "arm_order": pair_entry["arm_order"],
        "adapter": adapter.name,
        "model_requested": model,
        "model_reported": last_attempt["model_id_reported"],
        "provider_reported": last_attempt["provider_reported"],
        "reasoning_effort": reasoning_effort,
        "pinned_versions": protocol["pinned_versions"],
        "environment": environment,
        "prompt_hashes": {
            "prompt_sha256": prompt_info.get("prompt_sha256"),
            "common_brief_sha256": prompt_info.get("common_brief_sha256"),
            "capability_block_sha256": prompt_info.get("capability_block_sha256"),
        },
        "source_pbip_relpath": pbip_rel,
        "baseline_hashes": pre_original_hashes,
        "final_hashes": final_hashes,
        "final_parse_error": final_parse_error,
        "original_unchanged": original_unchanged,
        "started_at_utc": started_at,
        "finished_at_utc": utc_now_iso(),
        "budget": {"wall_seconds": wall_cap, "max_cost_usd": cost_cap},
        "agent_status": last_attempt["status"],
        "failure_classification": _classify_failure(last_attempt["status"]),
        "stop_reason": last_attempt["stop_reason"],
        "vqs_adopted": any(bool(a["vqs_adopted"]) for a in attempts),
        "attempt_count": len(attempts),
        "infra_retries_used": max(0, len(attempts) - 1),
        "wall_seconds_total": total_wall,
        "usage": agg_usage,
        "checkpoints": final_checkpoints,
        "capture": capture_result,
        "final_workspace_relpath": (
            final_pbip.relative_to(trial_dir).as_posix() if final_pbip is not None else None
        ),
        "attempts": attempts,
        "resumed_without_rerun": False,
    }
    atomic_write_json(record_path, record)
    return record


def run_trial(
    *,
    corpus_path: Path,
    protocol_path: Path,
    out_dir: Path,
    adapter: AgentAdapter,
    capture_adapter: CaptureAdapter | None = None,
    task_ids: list[str] | None = None,
    seed: int | None = None,
    repetitions: int = 1,
    model: str | None = None,
    reasoning_effort: str | None = None,
    trial_id: str | None = None,
    repo_root: Path = REPO_ROOT,
    resume: bool = True,
    environment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a paired, counterbalanced A/B trial and write atomic manifests/records."""
    protocol = load_json(protocol_path)
    corpus = load_json(corpus_path)
    tasks_by_id = {t["task_id"]: t for t in corpus["tasks"]}

    if task_ids is None:
        selected = [t["task_id"] for t in corpus["tasks"] if t.get("availability") == "in_repo_ready"]
    else:
        missing = [tid for tid in task_ids if tid not in tasks_by_id]
        if missing:
            raise BenchmarkDataError(f"unknown task IDs: {missing}")
        selected = list(task_ids)

    if not selected:
        raise BenchmarkDataError("no eligible tasks selected for trial")

    effective_seed = (
        int(seed) if seed is not None else int(protocol["randomization"]["default_seed"])
    )
    effective_trial_id = trial_id or f"trial-seed{effective_seed}"
    schedule = assign_pair_orders(selected, seed=effective_seed, repetitions=repetitions)
    env_info = environment if environment is not None else collect_environment_inventory()

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": "vqs.agentic-design-trial-manifest/1",
        "trial_id": effective_trial_id,
        "experiment_id": protocol["experiment_id"],
        "created_at_utc": utc_now_iso(),
        "seed": effective_seed,
        "repetitions": repetitions,
        "adapter": adapter.name,
        "model_requested": model,
        "reasoning_effort": reasoning_effort,
        "selected_task_ids": selected,
        "schedule": schedule,
        "pinned_versions": protocol["pinned_versions"],
        "environment": env_info,
    }
    atomic_write_json(out_dir / "trial_manifest.json", manifest)

    records: list[dict[str, Any]] = []
    for pair in schedule:
        task = tasks_by_id[pair["task_id"]]
        for arm in pair["arm_order"]:
            rec = execute_single_run(
                protocol=protocol,
                trial_id=effective_trial_id,
                task=task,
                pair_entry=pair,
                arm=arm,
                adapter=adapter,
                capture_adapter=capture_adapter,
                trial_dir=out_dir,
                repo_root=repo_root,
                model=model,
                reasoning_effort=reasoning_effort,
                environment=env_info,
                resume=resume,
            )
            records.append(rec)

    summary = {
        "trial_id": effective_trial_id,
        "seed": effective_seed,
        "pair_count": len(schedule),
        "run_count": len(records),
        "completed_runs": sum(1 for r in records if r["agent_status"] == "completed"),
        "failed_runs": sum(1 for r in records if r["agent_status"] != "completed"),
        "all_originals_unchanged": all(r["original_unchanged"] for r in records),
        "records": [r["run_id"] for r in records],
    }
    atomic_write_json(out_dir / "trial_summary.json", summary)
    return summary


def _make_adapter(
    name: str,
    mock_mode: str,
    *,
    arm_a_bin_dir: str | None = None,
    arm_b_bin_dir: str | None = None,
    arm_b_python: str | None = None,
) -> AgentAdapter:
    if name == "mock":
        return MockAgentAdapter(mode=mock_mode)
    if name == "claude_code":
        return ClaudeCodeAdapter(
            arm_a_bin_dir=Path(arm_a_bin_dir) if arm_a_bin_dir else None,
            arm_b_bin_dir=Path(arm_b_bin_dir) if arm_b_bin_dir else None,
            arm_b_python=Path(arm_b_python) if arm_b_python else None,
        )
    if name == "codex_cli":
        return CodexCliAdapter()
    raise BenchmarkDataError(f"unknown adapter: {name}")


def _make_capture_adapter(name: str, pid: int | None) -> CaptureAdapter | None:
    if name == "none":
        return None
    if name == "mock":
        return MockCaptureAdapter()
    if name == "desktop_bridge":
        return DesktopBridgeCaptureAdapter(pid=pid)
    raise BenchmarkDataError(f"unknown capture adapter: {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #220 paired A/B benchmark runner.")
    parser.add_argument("--inventory", action="store_true", help="Print environment/CLI inventory and exit.")
    parser.add_argument("--task", action="append", dest="tasks", help="Task ID(s) to execute.")
    parser.add_argument("--corpus", default=str(BENCHMARK_ROOT / "tasks" / "pilot_corpus.json"))
    parser.add_argument("--protocol", default=str(BENCHMARK_ROOT / "protocol.json"))
    parser.add_argument("--adapter", choices=["mock", "claude_code", "codex_cli"], default="mock")
    parser.add_argument("--mock-mode", default="normal")
    parser.add_argument("--arm-a-bin-dir", default=None, help="Isolated bin/Scripts dir without VQS for Arm A.")
    parser.add_argument("--arm-b-bin-dir", default=None, help="Isolated bin/Scripts dir with VQS v0.5.0 for Arm B.")
    parser.add_argument("--arm-b-python", default=None, help="Python executable with VQS v0.5.0 for Arm B MCP.")
    parser.add_argument("--capture", choices=["none", "mock", "desktop_bridge"], default="none")
    parser.add_argument("--desktop-pid", type=int, default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--effort", default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--trial-id", default=None)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--out", default=None, help="Output directory for private trial artifacts.")
    args = parser.parse_args(argv)

    if args.inventory:
        print(json.dumps(collect_environment_inventory(), indent=2, sort_keys=True))
        return 0

    if not args.out:
        parser.error("--out is required unless --inventory is passed")

    summary = run_trial(
        corpus_path=Path(args.corpus),
        protocol_path=Path(args.protocol),
        out_dir=Path(args.out),
        adapter=_make_adapter(
            args.adapter,
            args.mock_mode,
            arm_a_bin_dir=args.arm_a_bin_dir,
            arm_b_bin_dir=args.arm_b_bin_dir,
            arm_b_python=args.arm_b_python,
        ),
        capture_adapter=_make_capture_adapter(args.capture, args.desktop_pid),
        task_ids=args.tasks,
        seed=args.seed,
        repetitions=args.repetitions,
        model=args.model,
        reasoning_effort=args.effort,
        trial_id=args.trial_id,
        resume=not args.no_resume,
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
