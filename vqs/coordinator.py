"""Single orchestrated Power BI workflow (P0-U2): ``vqs run`` / ``vqs_run``.

One coordinator owns the whole static-plus-runtime sequence on the
shared engine (inspect -> static review -> live readiness -> baseline
capture -> safe proposal -> candidate repair -> verify -> candidate
reload -> answer regression -> affected-page recapture -> visual review
handoff -> remeasure -> summary) instead of duplicating logic in every
caller. Modes select how far the sequence goes (review | propose |
repair); scopes select whether runtime legs are requested (static |
desktop | release). Every stage records pass / fail / blocked /
not_run with its evidence: out-of-scope legs are not_run, requested
but unavailable capability is blocked with the exact missing piece,
never a guess. Resume revalidates sealed provenance before reusing
any prior stage.

P0-U5 outcome semantics: stages describe execution, while the sealed
summary additionally exposes quality_before / quality_after,
resolved / remaining / new findings, candidate status, promotion
status (always not-performed: the coordinator never promotes), and an
outcome (accepted / improved_not_accepted / not_accepted / regressed /
no_safe_fix / blocked / failed). Envelope pass requires the requested
acceptance scope to pass; a stage pass never implies quality
acceptance.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from vqs.repair.decisions import partition_decisions, public_view, typography_groups

TOOL_ID = "vqs.run"

MODES = ("review", "propose", "repair")
SCOPES = ("static", "desktop", "release")
RUNTIME_SCOPES = ("desktop", "release")

STAGE_ORDER = ("inspect", "review", "readiness", "baseline_capture",
               "answers_baseline", "propose", "owner_decisions", "repair", "verify",
               "candidate_reload", "answer_regression", "recapture",
               "handoff", "remeasure", "summary")


def bridge_present() -> bool:
    """Desktop Bridge CLI probe (monkeypatch point for adapter tests)."""
    return shutil.which("powerbi-desktop") is not None


def modeling_present() -> bool:
    """Modeling MCP launcher probe (monkeypatch point for adapter tests)."""
    return shutil.which("powerbi-modeling-mcp") is not None


def _stage(name: str, status: str, reason: str = "",
           run_id: str | None = None, run_dir: str | None = None,
           evidence: Any = None) -> dict[str, Any]:
    """One stage ledger entry; status is pass/fail/blocked/not_run."""
    record: dict[str, Any] = {"stage": name, "status": status}
    if reason:
        record["reason"] = reason
    if run_id is not None:
        record["run_id"] = run_id
    if run_dir is not None:
        record["run_dir"] = run_dir
    if evidence is not None:
        record["evidence"] = evidence
    return record


def _child_id(run_id: str, stage: str) -> str:
    """Deterministic child run id; resume mints fresh ones per run."""
    return f"{run_id}-{stage}"


def _candidate_reload_pid(stages: list) -> int | None:
    """Use only the latest successful reload and its positive Desktop PID."""
    for entry in reversed(stages):
        if isinstance(entry, dict) and entry.get("stage") == "candidate_reload":
            evidence = entry.get("evidence")
            pid = evidence.get("pid") if isinstance(evidence, dict) else None
            return pid if entry.get("status") == "pass" and type(pid) is int and pid > 0 else None
    return None


def _unsupported_scope_answers(questions: Any) -> tuple[list[dict], list[dict]]:
    """Split DAX questions into supported and fail-closed unsupported ones.

    Questions whose scope carries non-empty filters/period stay
    fail-closed until supported; malformed entries block as well.
    """
    if not isinstance(questions, list):
        return [], [{"id": "?", "verdict": "blocked",
                     "reason": "dax questions must be a list"}]
    supported: list[dict] = []
    held: list[dict] = []
    for position, question in enumerate(questions):
        qid = (str(question.get("id", f"question-{position}"))
               if isinstance(question, dict) else f"question-{position}")
        if not isinstance(question, dict):
            held.append({"id": qid, "verdict": "blocked",
                         "reason": "malformed oracle question"})
            continue
        scope = question.get("scope", {})
        if not isinstance(scope, dict):
            held.append({"id": qid, "verdict": "blocked",
                         "reason": "question scope is not an object"})
            continue
        if scope.get("filters") or scope.get("period"):
            held.append({"id": qid, "verdict": "blocked",
                         "reason": "non-empty filters/period remain "
                                   "fail-closed until supported"})
            continue
        if not isinstance(question.get("dax"), str) or not question["dax"]:
            held.append({"id": qid, "verdict": "blocked",
                         "reason": "question needs a DAX string"})
            continue
        supported.append({"id": qid, "dax": question["dax"],
                          "scope": scope})
    return supported, held


def _optional_file_sha(path: str | None) -> str | None:
    """SHA-256 of an optional file; None when absent or unreadable."""
    from vqs.result_store import _bytes

    if not isinstance(path, str) or not path:
        return None
    try:
        return hashlib.sha256(_bytes(Path(path))).hexdigest()
    except (OSError, ValueError):
        return None


def _load_resume(run_root: str, resume_from: str) -> tuple[dict | None, str | None]:
    """Load a prior coordinator manifest; (manifest, None) or (None, error)."""
    from vqs.result_store import MANIFEST, _name, read_open_manifest, read_result
    from vqs.run_store import _manifest, verify_seal

    try:
        run_dir = Path(run_root) / _name(resume_from)
        manifest = _manifest(run_dir)
        if not isinstance(manifest, dict) or manifest.get("pipeline") != "vqs.run/1":
            return None, f"run {resume_from!r} is not a coordinator run"
        stages = []
        if manifest.get("schema") == MANIFEST:
            if manifest.get("status") == "active":
                manifest = read_open_manifest(run_dir)
            else:
                receipt = read_result(run_dir)
                stages = [entry for entry in receipt["envelope"]["stages"]
                          if entry["stage"] in ("review", "repair")]
        elif "schema" in manifest or verify_seal(run_dir):
            return None, f"prior run {resume_from!r} seal invalid"
        return {**manifest, "_stages": stages}, None
    except (OSError, ValueError, RecursionError) as exc:
        return None, f"prior run {resume_from!r} could not be verified: {exc}"


def _adoptable(stage: str, record: dict, ctx: dict) -> bool:
    """Check sealed review input after measuring facts for this attempt."""
    from vqs.run_store import _manifest, verify_seal

    if record.get("status") != "pass" or stage not in ("review", "repair"):
        return False
    path = Path(ctx["run_root"]) / record["run_id"]
    if verify_seal(path):
        return False
    if stage == "repair":
        return record["run_id"] == ctx.get("verified_repair_id")
    manifest = _manifest(path)
    return manifest["bindings"]["input_sha256"] == ctx["merged_sha256"]


def run_workflow(*, report_dir: str | None = None,
                 model_dir: str | None = None,
                 facts: dict | None = None,
                 mode: str = "review", scope: str = "static",
                 config: dict | None = None,
                 run_root: str = ".vqs-runs",
                 run_id: str | None = None,
                 resume_from: str | None = None,
                 candidate_root: str | None = None,
                 renders_dir: str | None = None,
                 plan_path: str | None = None,
                 fixer_id: str = "vqs-run",
                 pid: int | None = None,
                 authoring_backend: str = "auto",
                 live_answers: bool = False,
                 dax_questions: list | None = None,
                 modeling: Any = None,
                 reviewer: Any = None,
                 specialist_provider: Any = None,
                 baseline_bundle: str | None = None,
                 decisions: dict | None = None) -> dict[str, Any]:
    """Run the orchestrated Power BI workflow; never raises on bad input.

    Returns a ``vqs.run`` envelope whose ``stages`` ledger records every
    step with its evidence. See the module docstring for the sequence.
    """
    from vqs.config import default_config, policy_sha256, style_policy_issues
    from vqs.pipeline import _canonical_sha256, blocked_envelope
    from vqs.result_store import MANIFEST, PIPELINE, ReceiptError, _name, measure_subject, read_result
    from vqs.run_store import claim_artifact, create_run, release_artifact

    if mode not in MODES:
        return blocked_envelope(TOOL_ID, [
            f"mode must be one of {', '.join(MODES)}, got {mode!r}"])
    if scope not in SCOPES:
        return blocked_envelope(TOOL_ID, [
            f"scope must be one of {', '.join(SCOPES)}, got {scope!r}"])
    if not isinstance(run_root, str) or not run_root:
        return blocked_envelope(TOOL_ID, ["run_root must be a nonempty path"])
    if report_dir is None and facts is None:
        return blocked_envelope(TOOL_ID, ["provide report_dir or facts"])
    if report_dir is not None and not isinstance(report_dir, str):
        return blocked_envelope(TOOL_ID, ["report_dir must be a string path"])
    if facts is not None and not isinstance(facts, dict):
        return blocked_envelope(TOOL_ID, ["facts must be an object"])
    answers: dict | None = None
    if decisions is not None:
        from vqs.repair.decisions import load as load_answers

        answers, answer_issues = load_answers(decisions)
        if answer_issues:
            return blocked_envelope(TOOL_ID, [
                "decision answers rejected: " + issue
                for issue in answer_issues])
        if plan_path is not None:
            return blocked_envelope(TOOL_ID, [
                "pass either an owner plan or decision answers, not both"])
    runtime = scope in RUNTIME_SCOPES
    config = config if isinstance(config, dict) else default_config()
    config_issues = style_policy_issues(config)
    if config_issues:
        return blocked_envelope(TOOL_ID, config_issues)

    authoring_attestation_sha: str | None = None
    if mode == "repair":
        from vqs.powerbi.author import preflight as author_preflight

        authoring_receipt = author_preflight.check(authoring_backend)
        if authoring_receipt["status"] != "pass":
            return blocked_envelope(
                TOOL_ID, [authoring_receipt.get("reason", "authoring preflight blocked")],
                extra={"authoring_preflight": authoring_receipt})
        if runtime and authoring_receipt["assurance"] != "microsoft_structural_only":
            return blocked_envelope(
                TOOL_ID, [("Desktop/release repair requires verified Microsoft authoring "
                           "CLI and pinned official skill, not native/static fallback")],
                extra={"authoring_preflight": authoring_receipt})
        authoring_attestation_sha = hashlib.sha256(
            json.dumps(authoring_receipt, sort_keys=True, ensure_ascii=False,
                       allow_nan=False).encode("utf-8")).hexdigest()

    for label, value in (("model_dir", model_dir), ("candidate_root", candidate_root),
                         ("plan_path", plan_path)):
        if value is not None and (not isinstance(value, str) or not value):
            return blocked_envelope(TOOL_ID, [f"{label} must be a nonempty path"])
    try:
        run_root = os.path.abspath(run_root)
        report_dir, model_dir, candidate_root, plan_path = (
            os.path.abspath(path) if path is not None else None
            for path in (report_dir, model_dir, candidate_root, plan_path))
        rid = _name(run_id if run_id is not None else f"run-{uuid.uuid4().hex[:12]}")
    except (OSError, ValueError) as exc:
        return blocked_envelope(TOOL_ID, [f"invalid run input: {exc}"])
    if resume_from == rid:
        return blocked_envelope(TOOL_ID, ["resume requires a fresh run ID"])
    start = measure_subject(report_dir, model_dir, scope)
    digest = {"source_sha256": start["source_sha256"],
              "model_sha256": start["model_sha256"],
              "facts_sha256": _canonical_sha256(facts) if isinstance(facts, dict) else None,
              "config_sha256": _canonical_sha256(config),
              "effective_policy_sha256": policy_sha256(config)}
    plan_sha = _optional_file_sha(plan_path)
    if plan_path is not None and plan_sha is None:
        return blocked_envelope(TOOL_ID, ["could not read the supplied plan"])
    params = {"mode": mode, "scope": scope, "report_dir": report_dir, "model_dir": model_dir,
              **digest, "candidate_root": candidate_root, "plan_path": plan_path,
              "plan_sha256": plan_sha, "decisions_sha256": answers["sha256"] if answers else None,
              "authoring_backend": authoring_backend, "fixer_id": fixer_id,
              "authoring_attestation_sha256": authoring_attestation_sha}
    adopted = {}
    if resume_from is not None:
        prior, error = _load_resume(run_root, resume_from)
        if error is not None:
            return blocked_envelope(TOOL_ID, [error])
        assert prior is not None
        sealed = prior.get("params")
        if not isinstance(sealed, dict):
            return blocked_envelope(TOOL_ID, ["prior run has no parameter binding"])
        changed = sorted(name for name, value in params.items() if sealed.get(name) != value)
        if changed:
            return blocked_envelope(
                TOOL_ID, [(f"provenance changed since {resume_from!r}: "
                           f"{', '.join(changed)}; refusing blind resume")])
        adopted = {entry["stage"]: entry for entry in prior["_stages"]}
    prior_plan = None
    verified_repair_id = None
    if "repair" in adopted:
        try:
            receipt = read_result(Path(run_root) / resume_from, current=True)
        except ReceiptError as exc:
            return blocked_envelope(TOOL_ID, [f"prior candidate could not be verified: {exc}"])
        if receipt["changes"]["verification"] == "verified":
            prior_plan = receipt["envelope"]["plan"]
            verified_repair_id = adopted["repair"].get("run_id")
    manifest = {"schema": MANIFEST, "pipeline": PIPELINE, "params": params,
                "resumed_from": resume_from}
    lease = Path(run_root) / ".coordinator-leases"
    owner = uuid.uuid4().hex
    run_dir = None
    try:
        if not claim_artifact(lease, rid, owner):
            return blocked_envelope(TOOL_ID, [f"Run already claimed: {rid}"])
        try:
            run_dir = create_run(Path(run_root), rid, manifest)
            return _execute_run(
                run_dir, rid, params, digest, start, adopted, answers, facts, config,
                {"runtime": runtime, "run_root": run_root, "renders_dir": renders_dir, "pid": pid,
                 "live_answers": live_answers, "dax_questions": dax_questions,
                 "modeling": modeling, "reviewer": reviewer,
                 "specialist_provider": specialist_provider,
                 "baseline_bundle": baseline_bundle},
                verified_repair_id=verified_repair_id, prior_plan=prior_plan)
        finally:
            release_artifact(lease, rid, owner)
    except FileExistsError as exc:
        if run_dir is None:
            return blocked_envelope(TOOL_ID, [f"Run already exists: {rid}"])
        return blocked_envelope(TOOL_ID, [f"run receipt could not be finalized: {exc}"],
                                run_id=rid, run_dir=str(run_dir), scope=scope)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        return blocked_envelope(TOOL_ID, [f"run receipt could not be finalized: {exc}"],
                                run_id=rid, run_dir=str(run_dir) if run_dir else None, scope=scope)


def _execute_run(run_dir: Path, rid: str, params: dict, digest: dict, start: dict, adopted: dict,
                 answers: dict | None, facts: dict | None, config: dict, runtime_args: dict, *,
                 verified_repair_id: str | None, prior_plan: dict | None) -> dict:
    from vqs.pipeline import inspect_report, merge_review_facts, review_report
    from vqs.run_store import append_event

    mode, scope = params["mode"], params["scope"]
    report_dir, model_dir = params["report_dir"], params["model_dir"]
    run_root, runtime = runtime_args["run_root"], runtime_args["runtime"]
    ctx: dict[str, Any] = {"run_root": run_root, "digest": digest, "merged_sha256": None,
                          "verified_repair_id": verified_repair_id}
    stages: list[dict] = []
    state: dict[str, Any] = {"adopted": adopted, "answers": answers,
                             "config": config, "start": start, "prior_plan": prior_plan,
                             "source_sha256": digest["source_sha256"]}

    def record(entry: dict) -> dict:
        stages.append(entry)
        append_event(run_dir, {"kind": "stage", **entry})
        return entry

    def adopted_record(name: str) -> dict | None:
        record_ = adopted.get(name)
        if record_ is not None and _adoptable(name, record_, ctx):
            return record(record_)
        return None

    append_event(run_dir, {"kind": "started", "mode": mode, "scope": scope})
    if report_dir is not None:
        inspected = inspect_report(report_dir, model_dir, config)
        if inspected["verdict"] == "blocked":
            record(_stage("inspect", "blocked", "; ".join(inspected["blocked_reasons"]) or "inspect blocked",
                          evidence={"coverage": inspected["coverage"]}))
            return _finish(run_dir, rid, stages, state, mode, scope, run_root)
        state["facts"] = inspected["facts"]
        state["coverage"] = inspected["coverage"]
        record(_stage("inspect", "pass", evidence={"coverage": inspected["coverage"]}))
    else:
        assert isinstance(facts, dict)
        state["facts"] = facts
        state["coverage"] = facts.get("coverage", {})
        coverage = state["coverage"] if isinstance(state["coverage"], dict) else {}
        record(_stage("inspect", "pass", reason="caller facts", evidence={"coverage": coverage}))
    merged = merge_review_facts(state["facts"], config)
    ctx["merged_sha256"] = hashlib.sha256(json.dumps(
        merged, sort_keys=True, ensure_ascii=False, default=str).encode(
            "utf-8")).hexdigest()
    state["merged"] = merged
    # -- review (static verdict; runtime legs are separate stages) -----
    entry = adopted_record("review")
    if entry is None:
        reviewed = review_report(report_dir=report_dir, model_dir=model_dir,
                                 facts=state["facts"] if report_dir is None else None,
                                 config=config, run_root=run_root,
                                 run_id=_child_id(rid, "review"),
                                 _result_bind_subject=True)
        if reviewed.get("run_id") is not None:
            provenance = reviewed["provenance"]
            if (provenance.get("facts_sha256") != ctx["merged_sha256"]
                    or any(provenance.get(key) != start[key] for key in ("source_sha256", "model_sha256"))):
                raise ValueError("review child measured different source, model, or facts")
        state["review_id"] = reviewed.get("run_id")
        state["review_dir"] = reviewed.get("run_dir")
        state["review_verdict"] = reviewed["verdict"]
        state["review_coverage"] = reviewed.get("coverage", {})
        state["review_findings"] = reviewed.get("findings", [])
        if reviewed["verdict"] == "blocked":
            record(_stage("review", "blocked",
                          "; ".join(reviewed["blocked_reasons"])
                          or "review blocked",
                          run_id=reviewed.get("run_id"),
                          run_dir=reviewed.get("run_dir")))
            return _finish(run_dir, rid, stages, state, mode, scope,
                           run_root)
        record(_stage("review", "pass",
                      reason=f"static verdict {reviewed['verdict']}",
                      run_id=reviewed.get("run_id"),
                      run_dir=reviewed.get("run_dir"),
                      evidence={"verdict": reviewed["verdict"],
                                "findings": reviewed.get("findings", [])}))
    else:
        state["review_id"] = entry.get("run_id")
        state["review_dir"] = entry.get("run_dir")
        evidence = entry.get("evidence")
        state["review_verdict"] = (evidence.get("verdict")
                                   if isinstance(evidence, dict) else None)
        state["review_findings"] = (evidence.get("findings")
                                    if isinstance(evidence, dict) else None)
    # -- G0 intelligent visual QA static audit & capture plan (R03) ------
    if report_dir is not None:
        state["visual_qa_static"] = _static_visual_qa(
            report_dir, baseline_bundle=runtime_args.get("baseline_bundle"))
    # -- readiness (runtime scopes only) --------------------------------
    if not runtime:
        record(_stage("readiness", "not_run",
                      reason="static scope requests no live runtime"))
        state["ready"] = False
    else:
        from vqs.powerbi.desktop import desktop_spike_readiness

        if not config.get("data_permissions", {}).get(
                "allow_desktop", False):
            record(_stage(
                "readiness", "blocked",
                reason="desktop/release scope needs "
                       "data_permissions.allow_desktop"))
            state["ready"] = False
        else:
            readiness = desktop_spike_readiness()
            missing = readiness.get("missing", [])
            missing = [str(item) for item in missing
                       if isinstance(missing, list)]
            if readiness.get("verdict") != "ready":
                record(_stage(
                    "readiness", "blocked",
                    reason=("live runtime unavailable: "
                            + ", ".join(missing)
                            or "readiness blocked"),
                    evidence={"readiness": readiness}))
                state["ready"] = False
            else:
                state["ready"] = True
                record(_stage("readiness", "pass", evidence={
                    "readiness": readiness}))
    return _runtime_sequence(run_dir, rid, stages, state, ctx, record,
                             {**params, **runtime_args, "config": config})


def _static_visual_qa(report_dir: str, *, baseline_bundle: str | None = None) -> dict[str, Any]:
    """Run G0 deterministic spacing/fidelity audit and change-impact capture plan (R03)."""
    from vqs.capture_plan import plan_capture
    from vqs.visual.spacing_audit import audit_report_spacing

    out: dict[str, Any] = {}
    # Use the existing source-only premium analyzer in the coordinated run,
    # including candidate remeasurement. No intent is invented and advisory
    # findings are deliberately not acceptance gates or edit authority.
    try:
        from vqs.premium import audit as audit_story

        story = audit_story(report_dir)
        out["story"] = {
            "status": story["status"],
            "source_sha256": story["source_sha256"],
            "finding_count": len(story["findings"]),
            "top_three": story["top_three"],
            "authority": "source-only advisory; no acceptance or repair authority",
        }
    except (OSError, ValueError, TypeError, KeyError) as exc:
        out["story"] = {"status": "blocked", "reason": str(exc)}
    try:
        spacing = audit_report_spacing(report_dir)
        out["spacing_status"] = spacing["status"]
        out["spacing_source_sha256"] = spacing["source_sha256"]
        out["spacing_finding_count"] = spacing["finding_count"]
        out["fidelity_coverage"] = spacing.get("fidelity_coverage")
    except (OSError, ValueError, TypeError) as exc:
        out["spacing_status"] = "blocked"
        out["spacing_error"] = str(exc)
    try:
        plan = plan_capture(
            report_dir,
            baseline_bundle=baseline_bundle,
            allow_unresolved_model=True,
        )
        out["capture_plan"] = {
            "strategy": plan["strategy"],
            "total_pages": plan["total_pages"],
            "capture_count": plan["capture_count"],
            "reused_count": plan["reused_count"],
            "data_snapshot_proven": plan["data_snapshot_proven"],
            "cross_revision_reuse_enabled": plan["cross_revision_reuse_enabled"],
        }
    except (OSError, ValueError, TypeError) as exc:
        out["capture_plan"] = {"status": "blocked", "reason": str(exc)}
    return out


def _capture_stage(name: str, report: str, renders: str, pid: int | None,
                   record: Any, adopted: dict, ctx: dict,
                   owned_candidate: bool = False,
                   baseline_bundle: str | None = None,
                   affected_pages: list[str] | None = None,
                   modeling: Any = None) -> dict:
    """Attempt a real Bridge capture; BLOCKED with the exact refusal.

    ``owned_candidate`` is True only for a run-opened disposable
    candidate (fresh PID + exact path + sealed source + run lease);
    capturing the original or a user-owned instance always keeps
    the strict save-state refusal.
    """
    from datetime import UTC, datetime

    from vqs.capture import capture
    from vqs.evidence import digest as file_digest

    prior = adopted.get(name)
    if prior is not None and _adoptable(name, prior, ctx):
        return record(prior)
    kwargs: dict[str, Any] = {"pid": pid, "owned_candidate": owned_candidate}
    if baseline_bundle is not None:
        kwargs["baseline_bundle"] = baseline_bundle
    if modeling is not None:
        kwargs["modeling"] = modeling
    try:
        manifest = capture(report, renders, **kwargs)
    except (OSError, LookupError, ValueError, TypeError) as exc:
        return record(_stage(name, "blocked",
                             f"{type(exc).__name__}: {exc}"))
    fps = manifest.get("page_fingerprints")
    manifest_path = Path(renders) / "capture-manifest.json"
    manifest_sha: str | None = None
    try:
        if manifest_path.is_file():
            manifest_sha = file_digest(manifest_path)
    except (OSError, ValueError):
        manifest_sha = None
    desktop_info = manifest.get("desktop") if isinstance(manifest.get("desktop"), dict) else {}
    observed_pid = desktop_info.get("pid")
    if type(observed_pid) is not int or observed_pid <= 0:
        observed_pid = pid if (type(pid) is int and pid > 0) else None
    ev: dict[str, Any] = {
        "renders": renders,
        "source_sha256": manifest.get("source_sha256"),
        "pages": sorted((manifest.get("page_images") or {}).keys()),
        "capture_manifest_sha256": manifest_sha,
        "captured_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "desktop_pid": observed_pid,
    }
    if isinstance(manifest.get("capture_strategy"), str):
        ev["capture_strategy"] = manifest["capture_strategy"]
    if isinstance(fps, dict):
        ev["data_snapshot_attested"] = bool(fps.get("data_snapshot_attested", False))
    diagnostic = Path(renders) / "capture-work.json"
    try:
        # Telemetry is not capture authority. Do not copy arbitrary fields,
        # paths, or stale/inconsistent counts into the coordinator ledger.
        if not diagnostic.is_symlink() and diagnostic.stat().st_size <= 4096:
            work = json.loads(diagnostic.read_text(encoding="utf-8"))
            keys = ("screenshot_all_requests", "all_request_pages", "single_page_requests",
                    "warmup_requests", "bridge_screenshot_requests", "requested_page_attempts",
                    "fresh_verified_pages", "carried_verified_pages")
            if (isinstance(work, dict) and work.get("status") == "manifest_written"
                    and all(type(work.get(key)) is int and work[key] >= 0 for key in keys)
                    and work["screenshot_all_requests"] <= 1 and work["warmup_requests"] <= 1
                    and work["bridge_screenshot_requests"] == (
                        work["screenshot_all_requests"] + work["single_page_requests"] + work["warmup_requests"])
                    and work["requested_page_attempts"] == (
                        work["all_request_pages"] + work["single_page_requests"] + work["warmup_requests"])
                    and work["fresh_verified_pages"] + work["carried_verified_pages"] == len(ev["pages"])):
                ev["capture_work"] = {key: work[key] for key in keys}
    except (OSError, ValueError, TypeError):
        pass  # absent/invalid diagnostic remains unknown
    if affected_pages is not None:
        ev["affected_pages"] = sorted(set(affected_pages))
    return record(_stage(name, "pass", run_dir=None, evidence=ev))


def _connect_modeling(params: dict) -> tuple[Any, bool, Any]:
    """Connect the live model; (client, owned, proof) or raise."""
    from vqs.powerbi.modeling import StdioModelingClient

    client = params["modeling"]
    if client is None:
        client = StdioModelingClient()
        return client, True, client.connect()
    return client, False, client.connect()


def _answers_collect(questions: list, client: Any) -> dict:
    """Collect supported DAX questions; unsupported stay fail-closed.

    The port reports per-question ``observed`` rows; anything else
    (port blocks, held-back scopes) blocks the collection.
    """
    from vqs.repair.answers import collect_answers

    if not isinstance(questions, list) or not questions:
        return {"verdict": "blocked", "reason": "answer questions are empty or malformed",
                "questions": {}}
    supported, held = _unsupported_scope_answers(questions)
    collected: dict[str, Any] = {}
    if supported:
        try:
            result = collect_answers(client, supported)
        except (ValueError, TypeError, AttributeError) as exc:
            return {"verdict": "blocked",
                    "reason": f"answer collection failed: {exc}",
                    "held": held}
        collected = result if isinstance(result, dict) else {}
    # Preserve the query/scope evidence with each observed result: the
    # regression stage rebuilds the identical scoped query from the
    # persisted baseline, so dropping dax/scope here would make that
    # rebuild unprovable (empty DAX blocks as unasked).
    asked = {item["id"]: item for item in supported
             if isinstance(item, dict) and isinstance(item.get("id"), str)}
    for qid, item in collected.items():
        if (isinstance(item, dict) and item.get("verdict") == "observed"
                and qid in asked):
            item["dax"] = asked[qid]["dax"]
            item["scope"] = asked[qid]["scope"]
    merged = dict(collected)
    for item in held:
        merged[item["id"]] = {"verdict": "blocked",
                              "reason": item["reason"]}
    bad = sorted(qid for qid, item in merged.items()
                 if not (isinstance(item, dict)
                         and item.get("verdict") == "observed"
                         and isinstance(item.get("rows"), list)))
    if bad:
        return {"verdict": "blocked",
                "reason": "answer evidence incomplete: "
                          + ", ".join(bad),
                "questions": merged}
    return {"verdict": "pass", "questions": merged}


def _answers_baseline(params: dict, record: Any, adopted: dict,
                      ctx: dict, run_dir: Any) -> dict:
    """Live answer baseline; fail-closed without a reachable model."""
    questions = params["dax_questions"]
    if not questions:
        return record(_stage("answers_baseline", "not_run",
                             reason="no DAX questions configured"))
    if not params["runtime"]:
        return record(_stage("answers_baseline", "blocked",
                             reason="static scope has no live model"))
    if not modeling_present():
        return record(_stage(
            "answers_baseline", "blocked",
            reason="answer collection needs the modeling MCP launcher "
                   "(powerbi-modeling-mcp) on PATH"))
    if not params["live_answers"]:
        return record(_stage(
            "answers_baseline", "blocked",
            reason="live answer collection needs explicit live_answers "
                   "opt-in"))
    if not isinstance(questions, list):
        return record(_stage("answers_baseline", "blocked",
                             reason="dax questions must be a list"))
    # Existing baseline receipts do not bind the actual loaded local model,
    # selected Desktop PID and question scope to the report source. Reusing
    # or collecting one here could query another model and report a false
    # pass. Until the source-bound data-evidence contract is independently
    # reviewed, do not connect and do not reuse legacy baseline receipts.
    return record(_stage(
        "answers_baseline", "blocked",
        reason="source-bound Desktop/model answer evidence is unavailable; "
               "a reviewed data-evidence contract is required (issue #131)"))


def _geometry_page(op: object) -> str | None:
    if not isinstance(op, dict):
        return None
    path = op.get("path")
    selector = op.get("selector")
    if (isinstance(path, list) and path and path[0] == "position"
            and isinstance(selector, dict) and isinstance(selector.get("page"), str)):
        return selector["page"]
    return None


def _same_geometry(a: dict, b: dict) -> bool:
    # Metadata fields such as reason/basis are not the mutation itself.
    # Compare JSON mutation identities without Python's bool == int coercion.
    def identity(op: dict) -> str:
        fields = {key: op.get(key)
                  for key in ("selector", "path", "old", "value", "type", "writes")}
        fields["target"] = op.get("target", "visual")
        return json.dumps(fields, sort_keys=True, allow_nan=False)
    return identity(a) == identity(b)


def _held_geometry(op: dict, reason: str) -> dict:
    return {"type": op.get("type"), "selector": op.get("selector"),
            "path": op.get("path"), "reason": reason,
            "decision": "held_unsupported_operation"}


def _with_operations(plan: dict, ops: list[dict]) -> dict | None:
    if not ops:
        return None
    return {**plan, "operations": ops,
            "write_targets": sorted({target for op in ops for target in op.get("writes", [])}),
            # Preserve conservative existing affected-page scope (theme etc.).
            "affected_pages": sorted(set(plan.get("affected_pages") or [])
                                     | {op["selector"]["page"] for op in ops
                                        if isinstance(op.get("selector"), dict)
                                        and isinstance(op["selector"].get("page"), str)})}


def _merge_spacing_batch(base: dict | None, spacing: dict) -> tuple[dict | None, list[dict], list[dict]]:
    """Page-atomic merge: only reuse existing geometry if it matches the proved batch."""
    existing = list(base.get("operations") or []) if isinstance(base, dict) else []
    proposed = list(spacing.get("operations") or [])
    retained: list[dict] = []
    held: list[dict] = []
    pages = sorted({page for op in proposed if (page := _geometry_page(op)) is not None})
    for page in pages:
        batch = [op for op in proposed if _geometry_page(op) == page]
        competing = [op for op in existing if _geometry_page(op) == page]
        if (any(not any(_same_geometry(op, proof) for proof in batch) for op in competing)
                or any(sum(_same_geometry(op, proof) for op in competing) > 1 for proof in batch)):
            # Keeping the existing fragment (even an identical member) would
            # violate the batch proof. Hold ALL geometry on this page.
            existing = [op for op in existing if _geometry_page(op) != page]
            held_ops = list(batch)
            held_ops.extend(op for op in competing
                            if not any(_same_geometry(op, proof) for proof in batch))
            held.extend(_held_geometry(op, "verified page batch conflicts with existing geometry")
                        for op in held_ops)
            continue
        for op in batch:
            if not any(_same_geometry(op, old) for old in existing):
                existing.append(op)
        retained.extend(batch)
    return _with_operations(base if isinstance(base, dict) else spacing, existing), retained, held


def _preserve_spacing_batches(plan: dict | None, spacing_ops: list[dict]) -> tuple[dict | None, list[dict], list[dict]]:
    """A metadata refusal must not leave the unverified remainder of a page batch."""
    if not isinstance(plan, dict):
        return None, [], []
    ops = list(plan.get("operations") or [])
    retained: list[dict] = []
    held: list[dict] = []
    pages = sorted({page for op in spacing_ops if (page := _geometry_page(op)) is not None})
    for page in pages:
        batch = [op for op in spacing_ops if _geometry_page(op) == page]
        removed = [op for op in ops if _geometry_page(op) == page]
        if (len(removed) == len(batch)
                and all(sum(_same_geometry(proof, op) for op in removed) == 1 for proof in batch)):
            retained.extend(batch)
            continue
        ops = [op for op in ops if _geometry_page(op) != page]
        held.extend(_held_geometry(op, "metadata partition broke verified page batch")
                    for op in removed)
    return _with_operations(plan, ops), retained, held


def _runtime_sequence(run_dir: Any, rid: str, stages: list,
                      state: dict, ctx: dict, record: Any,
                      params: dict) -> dict:
    """Capture, propose, repair, verify, reload, recapture, handoff, remeasure."""
    from vqs.pipeline import _repair_candidate, propose_candidates, repair_candidate
    from vqs.result_store import _bytes, _decode

    mode, runtime = params["mode"], params["runtime"]
    run_root = params["run_root"]
    adopted = state["adopted"]
    report_dir = params["report_dir"]

    def finish_early() -> dict:
        # A blocked plan must not discard the one current-source capture
        # already paid for. Preserve local evidence with the same capture
        # proof and no optional reviewer/specialist spend.
        if (runtime and mode == "repair" and not state.get("candidate")
                and state.get("baseline_renders")
                and any(e.get("stage") == "baseline_capture" and e.get("status") == "pass"
                        for e in stages)
                and not any(e.get("stage") == "handoff" for e in stages)):
            state["_run_id"] = rid
            state["_stages"] = stages
            record(_handoff_stage(
                {**params, "reviewer": None, "specialist_provider": None},
                state, state["baseline_renders"], run_dir, str(run_dir / "handoff-bundle")))
        return _finish(run_dir, rid, stages, state, mode, params["scope"], run_root)

    # -- baseline capture (runtime only, needs readiness) ---------------
    if not runtime:
        record(_stage("baseline_capture", "not_run",
                      reason="static scope requests no live runtime"))
    elif not state.get("ready"):
        record(_stage("baseline_capture", "not_run",
                      reason="readiness did not pass"))
    elif report_dir is None:
        record(_stage("baseline_capture", "blocked",
                      reason="capture needs a report directory"))
    else:
        renders = params["renders_dir"] or str(run_dir / "renders-baseline")
        state["baseline_renders"] = renders
        cap_kwargs: dict[str, Any] = {}
        if params.get("baseline_bundle") is not None:
            cap_kwargs["baseline_bundle"] = params["baseline_bundle"]
        if params.get("modeling") is not None:
            cap_kwargs["modeling"] = params["modeling"]
        cap_entry = _capture_stage("baseline_capture", report_dir, renders,
                                   params["pid"], record, adopted, ctx, **cap_kwargs)
        # S03: Automatically seal this run's verified baseline capture bundle
        # in repair mode so recapture can reference it cleanly.
        if (mode == "repair"
                and isinstance(cap_entry, dict)
                and cap_entry.get("status") == "pass"):
            from vqs.review.bundle import pack as pack_bundle

            base_bundle_dir = run_dir / "baseline-bundle"
            if not base_bundle_dir.exists():
                try:
                    pack_bundle(report_dir, renders, str(base_bundle_dir), params["fixer_id"])
                    state["run_baseline_bundle"] = str(base_bundle_dir)
                except (OSError, ValueError, TypeError):
                    state["run_baseline_bundle"] = None
            else:
                state["run_baseline_bundle"] = str(base_bundle_dir)
    # -- answers baseline (propose/repair modes) ------------------------
    if mode == "review":
        record(_stage("answers_baseline", "not_run",
                      reason="answers baseline belongs to propose/repair "
                             "modes"))
    else:
        entry = _answers_baseline(params, record, adopted, ctx, run_dir)
        state["answers_path"] = ((entry.get("evidence") or {}).get(
            "answers_path") if isinstance(entry.get("evidence"), dict)
            else None)
    # -- propose (propose/repair modes) ----------------------------------
    if mode == "review":
        record(_stage("propose", "not_run",
                      reason="review mode stops after the static verdict"))
        state["plan"] = None
    else:
        triage = propose_candidates(run_root, state["review_id"],
                                    state["merged"],
                                    source_sha256=state.get("source_sha256"))
        if triage["verdict"] == "blocked":
            record(_stage("propose", "blocked",
                          "; ".join(triage["blocked_reasons"])
                          or "propose blocked",
                          run_id=triage.get("run_id"),
                          run_dir=triage.get("run_dir")))
            return finish_early()
        state["triage"] = triage
        merged_plan = triage.get("plan")
        merged_candidates = list(triage.get("candidates", []))
        spacing_candidates: list[dict[str, Any]] = []
        spacing_ops: list[dict] = []
        held_operations: list[dict[str, Any]] = []
        # Geometry proof is about a complete page batch, not independent
        # operations. Never splice in a partial batch on a conflicting page.
        # The default static fix/propose path must use the same proven
        # source-only spacing solver. It needs no Desktop or vision provider.
        # Do not silently replace the established automatic geometry plan
        # in static mode. Its overlap/bounds fixes have their own proof
        # contract; a separate spacing batch must be remeasured on the
        # resulting candidate, not spliced into the same source revision.
        existing_geometry = any(_geometry_page(op) is not None
                                for op in (merged_plan or {}).get("operations", []))
        if not runtime and existing_geometry:
            state.setdefault("visual_qa_static", {})["spacing_repair"] = {
                "status": "deferred_existing_geometry",
                "reason": "apply and verify the existing geometry plan first; remeasure its candidate",
            }
        if (report_dir is not None and params.get("plan_path") is None
                and (runtime or not existing_geometry)):
            try:
                from vqs.repair.spacing_repair import build_spacing_plan

                sp_built = build_spacing_plan(report_dir)
                if sp_built.get("source_sha256") == state.get("source_sha256"):
                    state.setdefault("visual_qa_static", {})["spacing_repair"] = {
                        "verification": sp_built.get("verification"),
                        "held": sp_built.get("held", []),
                    }
                if (sp_built.get("edits")
                        and (sp_built.get("verification") or {}).get("net_improvement_verified") is True):
                    if sp_built.get("source_sha256") != state.get("source_sha256"):
                        held_operations.append({
                            "decision": "held_unsupported_operation",
                            "reason": "spacing batch source differs from the run-start source",
                        })
                    else:
                        merged_plan, spacing_ops, held = _merge_spacing_batch(
                            merged_plan, sp_built["plan"])
                        held_operations.extend(held)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                spacing_ops = []
                held_operations.append({
                    "decision": "held_unsupported_operation",
                    "reason": f"spacing planning unavailable: {exc}",
                })
        if (isinstance(merged_plan, dict)
                and report_dir is not None
                and params.get("plan_path") is None):
            from vqs.powerbi.author import compile as metadata_compiler
            from vqs.powerbi.author import preflight as author_preflight

            toolchain = author_preflight.check(params["authoring_backend"])
            if (isinstance(toolchain, dict)
                    and toolchain.get("status") == "pass"
                    and toolchain.get("validation_provider") == "microsoft"):
                partitioned = metadata_compiler.partition_plan(
                    merged_plan, report_dir, toolchain)
                if partitioned.get("status") == "partial":
                    merged_plan = partitioned["executable_plan"]
                    held_operations.extend(partitioned.get("held_operations") or [])
                elif partitioned.get("status") == "blocked":
                    held_operations.extend(partitioned.get("held_operations") or [{
                        "decision": "held_unsupported_operation",
                        "reason": partitioned.get("reason") or "metadata partition blocked",
                    }])
                    # No executable plan means no permission to run the original.
                    merged_plan = None
        guarded_spacing_pages = {_geometry_page(op) for op in spacing_ops}
        guarded_spacing_pages.update(_geometry_page(op) for op in held_operations)
        guarded_spacing_pages.discard(None)
        if spacing_ops:
            merged_plan, spacing_ops, held = _preserve_spacing_batches(merged_plan, spacing_ops)
            held_operations.extend(held)
            spacing_candidates = [
                {"check": "visual.spacing_audit", "type": op["type"],
                 "selector": op["selector"], "path": op["path"], "reason": op.get("reason", "")}
                for op in spacing_ops
            ]
            merged_candidates.extend(spacing_candidates)
        state["guarded_spacing_pages"] = guarded_spacing_pages
        state["spacing_solver_used"] = bool(spacing_ops)
        state["plan"] = merged_plan
        state["held_repair_operations"] = held_operations
        propose_ev: dict[str, Any] = {
            "candidates": merged_candidates,
            "decisions": triage.get("decisions", []),
            "source_sha256": triage.get("source_sha256"),
        }
        if spacing_candidates:
            propose_ev["spacing_candidates"] = spacing_candidates
        if held_operations:
            propose_ev["held_operations"] = held_operations
        propose_reason = (
            f"{len(merged_candidates)} candidate(s); "
            f"{len(triage.get('decisions', []))} decision(s)"
        )
        if held_operations:
            propose_reason += f"; {len(held_operations)} held operation(s)"
        record(_stage("propose", "pass",
                      reason=propose_reason,
                      run_id=triage.get("run_id"),
                      run_dir=triage.get("run_dir"),
                      evidence=propose_ev))
    # -- owner decisions (answers to needs_owner_decision questions) ----
    if not _owner_decisions(state, record, params):
        return finish_early()
    # -- repair (repair mode, needs a plan and a report directory) ------
    # An adopted sealed repair is reused (verify below revalidates it)
    # instead of re-executing against an occupied candidate root.
    prior_repair = adopted.get("repair")
    if mode != "repair":
        record(_stage("repair", "not_run",
                      reason=f"{mode} mode stops before repair"))
    elif (prior_repair is not None
            and _adoptable("repair", prior_repair, ctx)):
        if params["plan_path"] is None and state["plan"] != state["prior_plan"]:
            raise ValueError("revalidated repair plan differs from the prior result")
        if params["plan_path"] is not None:
            state["owner_plan_supplied"] = True
        state["plan"] = state["prior_plan"]
        evidence = prior_repair.get("evidence")
        evidence = evidence if isinstance(evidence, dict) else {}
        state["repair_id"] = prior_repair.get("run_id")
        state["repair_dir"] = prior_repair.get("run_dir")
        state["candidate"] = evidence.get("candidate")
        record(prior_repair)
    elif report_dir is None:
        record(_stage("repair", "blocked",
                      reason="repair needs a report directory"))
    else:
        plan = state.get("plan")
        plan_file = run_dir / "plan.json"
        if params["plan_path"] is not None:
            try:
                raw_plan = _bytes(Path(params["plan_path"]))
                if hashlib.sha256(raw_plan).hexdigest() != params["plan_sha256"]:
                    raise ValueError("supplied plan changed after opening the run")
                plan = _decode(raw_plan, pbir=True)
                state["owner_plan_supplied"] = True
            except (OSError, ValueError) as exc:
                plan = None
                record(_stage("repair", "blocked",
                              reason=f"unreadable owner plan: {exc}"))
                return finish_early()
            forged = _forged_owner_proofs(plan)
            if forged:
                record(_stage("repair", "blocked",
                              reason=("owner plan claims decision authority "
                                      "it cannot carry: " + ", ".join(forged)
                                      + ". A plan file is not a sealed "
                                      "owner decision; answer the question "
                                      "with `vqs decisions template` and "
                                      "`--decisions`")))
                return finish_early()
        if not isinstance(plan, dict) and _all_failures_waived(
                state, state.get("review_findings"), state.get("merged")):
            # Nothing left to edit: the owner waived every failing finding.
            # Acceptance below is computed on the reviewed original.
            state["quality_after"] = state.get("review_verdict")
            record(_stage("repair", "not_run",
                          reason=("nothing to edit: every failing finding "
                                  "is waived by a recorded owner decision")))
            return finish_early()
        if not isinstance(plan, dict):
            # A genuinely clean static report is an idempotent no-op, not a
            # failed repair. Do not equate missing/advisory evidence with
            # cleanliness, or extend this result to a native visual verdict.
            static = state.get("visual_qa_static") or {}
            story = static.get("story") or {}
            spacing_proof = static.get("spacing_repair") or {}
            if (not runtime and report_dir is not None
                    and state.get("review_verdict") == "pass"
                    and state.get("start", {}).get("status") == "verified"
                    and not state.get("triage", {}).get("decisions")
                    and not state.get("held_repair_operations")
                    and static.get("spacing_status") == "clean"
                    and static.get("spacing_source_sha256") == state.get("source_sha256")
                    and story.get("source_sha256") == state.get("source_sha256")
                    and story.get("finding_count") == 0
                    and not spacing_proof.get("held")
                    and isinstance(spacing_proof.get("verification"), dict)):
                state["quality_after"] = "pass"
                record(_stage("repair", "not_run",
                              reason="no edit needed: requested static checks are clean"))
                return finish_early()
            # Propose ALREADY ran during repair mode. Never tell an AI
            # consumer to re-run it, nor claim an automatic fix occurred.
            # Each decision has an exact check/reason, and the remaining
            # issue may be intentional design or require render evidence.
            decisions = state.get("triage", {}).get("decisions", [])
            checks = sorted({str(d.get("check")) for d in decisions
                             if isinstance(d, dict)
                             and isinstance(d.get("check"), str)})
            state["no_safe_fix"] = True
            record(_stage("repair", "blocked",
                          reason=("no source-provable automatic candidate "
                                  f"({len(decisions)} decision(s) across "
                                  f"{len(checks)} check(s)); "
                                  "see summary.repair_triage for exact "
                                  "unsupported/owner-evidence reasons"),
                          evidence={"decision_count": len(decisions),
                                    "checks": checks}))
            return finish_early()
        try:
            plan_file.write_text(json.dumps(plan, indent=2,
                                            ensure_ascii=False) + "\n",
                                 encoding="utf-8")
        except OSError as exc:
            record(_stage("repair", "blocked",
                          reason=f"cannot persist plan: {exc}"))
            return finish_early()
        state["plan"] = plan
        if params["candidate_root"] is not None:
            candidate = params["candidate_root"]
        else:
            stem = os.path.basename(os.path.abspath(report_dir or ""))
            for suffix in (".Report", ".report"):
                if stem.endswith(suffix):
                    stem = stem[: -len(suffix)]
                    break
            candidate = str(run_dir / "candidate-project"
                            / f"{stem}.Report")
        owner_operations = (state.get("sealed_owner_operations", frozenset())
                            if params["plan_path"] is None else frozenset())
        repair = _repair_candidate if owner_operations else repair_candidate
        owner_kwargs = {"sealed_owner_operations": owner_operations} if owner_operations else {}
        repaired = repair(
            str(plan_file), report_dir, candidate, run_root=run_root,
            run_id=_child_id(rid, "repair"),
            authoring_backend=params["authoring_backend"],
            authoring_assurance=("production" if runtime else "portable"),
            _result_subject=(params["model_dir"], params["scope"]), **owner_kwargs)
        state["repair_id"] = repaired.get("run_id")
        state["repair_dir"] = repaired.get("run_dir")
        if repaired["verdict"] == "blocked":
            record(_stage("repair", "blocked",
                          "; ".join(repaired["blocked_reasons"])
                          or "repair blocked",
                          run_id=repaired.get("run_id"),
                          run_dir=repaired.get("run_dir")))
            return finish_early()
        if repaired["verdict"] == "fail":
            record(_stage("repair", "fail",
                          "repair refused the plan",
                          run_id=repaired.get("run_id"),
                          run_dir=repaired.get("run_dir"),
                          evidence={"findings": repaired.get("findings",
                                                            [])}))
            return finish_early()
        state["candidate"] = candidate
        repaired_evidence = repaired.get("evidence")
        repaired_evidence = (repaired_evidence
                             if isinstance(repaired_evidence, list)
                             else [])
        state["candidate_source"] = (
            (repaired_evidence[0] if repaired_evidence else {}).get(
                "source_sha256")
            if isinstance(repaired_evidence[0] if repaired_evidence
                           else {}, dict) else None)
        repair_ev: dict[str, Any] = {
            "candidate": candidate,
            "affected_pages": (
                repaired.get("evidence") or [{}])[0].get(
                    "affected_pages", []),
        }
        if state.get("held_repair_operations"):
            repair_ev["held_operations"] = list(state["held_repair_operations"])
        record(_stage("repair", "pass",
                      run_id=repaired.get("run_id"),
                      run_dir=repaired.get("run_dir"),
                      evidence=repair_ev))
    return _verify_sequence(run_dir, rid, stages, state, ctx, record,
                            params)


def _report_pages(facts: Any) -> set[str]:
    """Page ids measured from the report (layout within-page facts)."""
    rules = facts.get("rules") if isinstance(facts, dict) else None
    within = (rules.get("layout.visuals_within_page")
              if isinstance(rules, dict) else None)
    pages = within.get("pages") if isinstance(within, dict) else None
    return {item["page"] for item in pages or []
            if isinstance(item, dict) and isinstance(item.get("page"), str)}


def _sealed_review_source(run_root: str, review_id: Any) -> str | None:
    """The reviewed source digest exactly as the review run sealed it."""
    if not isinstance(review_id, str):
        return None
    try:
        manifest = json.loads((Path(run_root) / review_id / "manifest.json")
                              .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    artifacts = manifest.get("artifacts") if isinstance(manifest, dict) else None
    source = artifacts.get("source_sha256") if isinstance(artifacts, dict) else None
    return source if isinstance(source, str) else None


def _owner_decisions(state: dict, record: Any, params: dict) -> bool:
    """Bind owner answers to the current decisions; False means blocked.

    Answers are validated against decisions synthesized from the sealed
    review of this exact revision (propose output in propose/repair
    modes). A stale digest, unknown id/option or conflicting edits block
    the run instead of applying a partial choice. Apply options extend
    the candidate plan (propose/repair); waivers are recorded for the
    acceptance decision. Nothing here edits the original report.
    """
    from vqs.pipeline import owner_operation_key
    from vqs.repair.decisions import resolve
    from vqs.repair.synthesize import build_plan, synthesize_plan

    answers = state.get("answers")
    if not answers:
        record(_stage("owner_decisions", "not_run",
                      reason="no decision answers supplied"))
        return True
    triage = state.get("triage")
    if isinstance(triage, dict):
        decisions = triage.get("decisions", [])
        source = triage.get("source_sha256")
    else:
        source = (_sealed_review_source(params["run_root"],
                                        state.get("review_id"))
                  or state.get("source_sha256"))
        from vqs.config import policy_sha256
        from vqs.repair.decisions import normalize_findings

        # Envelope findings must yield the same ids the template offered.
        decisions = synthesize_plan(
            normalize_findings(state.get("review_findings")),
            state.get("merged"), source_sha256=source,
            policy_sha256=policy_sha256(state.get("config")))["decisions"]
    state["decision_source_sha256"] = source
    resolved = resolve(answers, decisions, source)
    issues = list(resolved["issues"])
    operations = resolved["operations"]
    if operations and params["mode"] != "review" and not issues:
        plan = state.get("plan")
        base = list(plan.get("operations", [])) if isinstance(plan, dict) else []
        claimed = {(op["writes"][0], tuple(op["path"])): op.get("value")
                   for op in base if isinstance(op, dict)
                   and isinstance(op.get("writes"), list) and op["writes"]
                   and isinstance(op.get("path"), list)}
        extra = []
        for op in operations:
            key = (op["writes"][0], tuple(op["path"]))
            if key in claimed:
                if claimed[key] != op.get("value"):
                    issues.append(
                        "an answered option conflicts with an automatic "
                        f"candidate at {op['writes'][0]} {list(op['path'])}")
                continue
            if _geometry_page(op) in state.get("guarded_spacing_pages", set()):
                issues.append("an answered geometry option changes a verified spacing batch; "
                              "re-evaluate the combined page before applying")
                continue
            extra.append(op)
        if not issues:
            merged_ops = base + extra
            # Every report page, so shared theme/palette ops keep their
            # report-wide affected scope after owner ops are merged.
            pages = sorted(
                {str(op["selector"]["page"]) for op in merged_ops
                 if isinstance(op.get("selector"), dict)
                 and isinstance(op["selector"].get("page"), str)}
                | set(plan.get("affected_pages", [])
                      if isinstance(plan, dict) else [])
                | _report_pages(state.get("merged")))
            checks = list(plan.get("finding_checks", [])
                          if isinstance(plan, dict) else [])
            checks += [str(item["check"]) for item in resolved["answered"]
                       if item["effect"] == "apply"]
            state["plan"] = build_plan(
                merged_ops, pages,
                source_run_id=state.get("review_id"), source_sha256=source,
                facts_sha256=(plan.get("facts_sha256")
                              if isinstance(plan, dict) else None),
                finding_checks=checks)
            state["owner_decisions_applied"] = bool(extra)
            # The only owner-decision operations repair may execute: the
            # exact ones bound to these sealed answers.
            state["sealed_owner_operations"] = frozenset(
                owner_operation_key(op) for op in extra)
    evidence = {"owner": answers["owner"],
                "answers_sha256": answers["sha256"],
                "source_sha256": source,
                "answered": resolved["answered"],
                "waived_subjects": resolved["waived"],
                "edits": len(operations),
                "authority": ("owner decision for a disposable candidate "
                              "and scoped waivers only; not G2/G4 review "
                              "or G6 promotion")}
    if issues:
        record(_stage("owner_decisions", "blocked",
                      reason="; ".join(issues[:6]), evidence=evidence))
        return False
    state["waived_subjects"] = resolved["waived"]
    state["answered"] = resolved["answered"]
    state["deferred_ids"] = [item["decision_id"] for item in resolved["answered"]
                             if item["effect"] == "defer"]
    note = ("" if params["mode"] != "review" or not operations
            else "; edits apply only in propose/repair mode")
    record(_stage("owner_decisions", "pass",
                  reason=(f"{len(resolved['answered'])} answer(s): "
                          f"{len(operations)} edit(s), "
                          f"{len(resolved['waived'])} waiver(s){note}"),
                  evidence=evidence))
    return True


def _verify_sequence(run_dir: Any, rid: str, stages: list,
                     state: dict, ctx: dict, record: Any,
                     params: dict) -> dict:
    """Verify, reload, regress answers, recapture, hand off, remeasure."""
    from vqs.pipeline import verify_candidate

    mode, runtime = params["mode"], params["runtime"]
    run_root = params["run_root"]
    adopted = state["adopted"]

    def adopted_record(name: str) -> dict | None:
        record_ = adopted.get(name)
        if record_ is not None and _adoptable(name, record_, ctx):
            return record(record_)
        return None

    repaired = state.get("repair_id") is not None and any(
        entry["stage"] == "repair" and entry["status"] == "pass"
        for entry in stages)
    verified = False
    # -- verify (repair mode, revalidates adopted repairs too) ----------
    if mode != "repair":
        record(_stage("verify", "not_run",
                      reason=f"{mode} mode stops before verify"))
    elif not repaired:
        record(_stage("verify", "not_run",
                      reason="repair did not pass"))
    else:
        checked = verify_candidate(run_root=run_root,
                                   run_id=state["repair_id"])
        if checked["verdict"] == "blocked":
            record(_stage("verify", "blocked",
                          "; ".join(checked["blocked_reasons"])
                          or "verify blocked",
                          run_id=checked.get("run_id"),
                          run_dir=checked.get("run_dir")))
        elif checked["verdict"] == "fail":
            record(_stage("verify", "fail",
                          "candidate differs beyond the declared edits",
                          run_id=checked.get("run_id"),
                          run_dir=checked.get("run_dir"),
                          evidence={"findings": checked.get("findings",
                                                           [])}))
        else:
            verified = True
            record(_stage("verify", "pass",
                          run_id=checked.get("run_id"),
                          run_dir=checked.get("run_dir")))
    state["verified"] = verified
    geometry_guard = None
    if (mode == "repair" and verified
            and (runtime or state.get("spacing_solver_used") or state.get("owner_plan_supplied"))):
        # The new static spacing path has the same strict geometry proof as
        # Desktop. Explicit owner plans cannot bypass it. The historical
        # automatic/decision-only static path keeps its existing contract;
        # it still requires native acceptance for a visual quality claim.
        geometry_pages = {page for op in (state.get("plan") or {}).get("operations", [])
                          if (page := _geometry_page(op)) is not None}
        if geometry_pages:
            from vqs.repair.spacing_repair import compare_candidate_layout

            geometry_guard = compare_candidate_layout(
                params["report_dir"], state["candidate"],
                baseline_sha256=state.get("source_sha256"),
                candidate_sha256=_candidate_source_sha256(state),
                touched_pages=geometry_pages)
            state["geometry_guard"] = geometry_guard
    # -- candidate reload (runtime only, needs a verified candidate) ----
    if mode != "repair":
        record(_stage("candidate_reload", "not_run",
                      reason=f"{mode} mode stops before reload"))
    elif not runtime:
        record(_stage("candidate_reload", "not_run",
                      reason="static scope requests no live runtime"))
    elif not verified:
        record(_stage("candidate_reload", "not_run",
                      reason="candidate did not verify"))
    elif geometry_guard is not None and geometry_guard["status"] != "pass":
        record(_stage("candidate_reload", geometry_guard["status"],
                      reason="source geometry regression guard refused candidate before reload",
                      evidence={"geometry_guard": geometry_guard}))
    elif not state.get("ready"):
        record(_stage("candidate_reload", "blocked",
                      reason="Desktop readiness or permission did not pass"))
    else:
        from vqs.repair.runtime import (
            BridgeUnavailable,
            LocalBridgePort,
            bind_and_reload,
            open_candidate_instance,
            reload_instance,
        )

        candidate = state["candidate"]
        original = params["report_dir"]
        state["candidate_owned"] = False
        try:
            port = LocalBridgePort()
        except BridgeUnavailable as exc:
            record(_stage("candidate_reload", "blocked",
                          reason=f"{exc}. Open the disposable candidate "
                                 "in Desktop and pass its exact --pid, "
                                 "then resume."))
        else:
            try:
                if params["pid"] is not None:
                    instance = bind_and_reload(
                        port, original, candidate,
                        params["pid"], 10)
                    owned: bool = False
                else:
                    source = _candidate_source_sha256(state)
                    if not isinstance(source, str) or not source:
                        raise BridgeUnavailable(
                            "sealed candidate source digest unavailable; "
                            "open the disposable candidate in Desktop "
                            "and pass its exact --pid")
                    proof = open_candidate_instance(
                        port, original, candidate,
                        source_digest=source, run_lease=rid)
                    instance = reload_instance(port,
                                               proof["instance"])
                    owned = True
            except BridgeUnavailable as exc:
                record(_stage("candidate_reload", "blocked",
                              reason=f"{exc}. Open the disposable "
                                     "candidate in Desktop and pass its "
                                     "exact --pid, then resume."))
            else:
                state["candidate_owned"] = owned
                record(_stage("candidate_reload", "pass", evidence={
                    "pid": instance.get("pid"),
                    "owned_by_run": owned,
                    **({"geometry_guard": geometry_guard} if geometry_guard is not None else {})}))
    # -- answer regression (repair mode, needs a baseline) --------------
    if mode != "repair":
        record(_stage("answer_regression", "not_run",
                      reason=f"{mode} mode stops before regression"))
    elif not verified:
        record(_stage("answer_regression", "not_run",
                      reason="candidate did not verify"))
    elif not state.get("answers_path"):
        record(_stage("answer_regression", "not_run",
                      reason="no baseline answers to regress"))
    elif not runtime or not state.get("ready"):
        record(_stage("answer_regression", "blocked",
                      reason="Desktop readiness or permission did not pass"))
    elif _candidate_reload_pid(stages) is None:
        record(_stage("answer_regression", "blocked",
                      reason="candidate reload did not pass; "
                             "cannot compare live answers"))
    else:
        record(_answer_regression(params, state, run_dir))
    # -- recapture (runtime only, needs a verified candidate) ------------
    if mode != "repair":
        record(_stage("recapture", "not_run",
                      reason=f"{mode} mode stops before recapture"))
    elif not runtime:
        record(_stage("recapture", "not_run",
                      reason="static scope requests no live runtime"))
    elif not verified:
        record(_stage("recapture", "not_run",
                      reason="candidate did not verify"))
    elif not state.get("ready"):
        record(_stage("recapture", "blocked",
                      reason="Desktop readiness or permission did not pass"))
    elif _candidate_reload_pid(stages) is None:
        record(_stage("recapture", "blocked",
                      reason="candidate reload did not pass; cannot recapture"))
    else:
        renders = str(run_dir / "renders-candidate")
        repair_stage = next(
            (e for e in stages if isinstance(e, dict) and e.get("stage") == "repair"),
            {},
        )
        repair_ev = repair_stage.get("evidence") if isinstance(repair_stage, dict) else None
        affected_pages = (
            list(repair_ev.get("affected_pages", []))
            if isinstance(repair_ev, dict) and isinstance(repair_ev.get("affected_pages"), list)
            else None
        )
        recap_kwargs: dict[str, Any] = {
            "owned_candidate": bool(state.get("candidate_owned", False)),
        }
        effective_baseline = state.get("run_baseline_bundle") or params.get("baseline_bundle")
        if effective_baseline is not None:
            recap_kwargs["baseline_bundle"] = effective_baseline
        if affected_pages is not None:
            recap_kwargs["affected_pages"] = affected_pages
        if params.get("modeling") is not None:
            recap_kwargs["modeling"] = params["modeling"]
        recap_entry = _capture_stage("recapture", state["candidate"], renders,
                                     _candidate_reload_pid(stages), record, adopted, ctx,
                                     **recap_kwargs)
        if recap_entry.get("status") == "pass":
            state["candidate_renders"] = renders
    # -- visual review handoff -------------------------------------------
    if not runtime:
        record(_stage("handoff", "not_run",
                      reason="static scope requests no visual evidence"))
    else:
        renders = state.get("candidate_renders") or state.get(
            "baseline_renders")
        if renders is None:
            record(_stage("handoff", "blocked",
                          reason="no renders to hand off"))
        elif params["report_dir"] is None and state.get(
                "candidate_renders") is None:
            record(_stage("handoff", "blocked",
                          reason="handoff needs the report directory"))
        else:
            state["_run_id"] = rid
            state["_stages"] = stages
            handoff_params = params
            if mode == "repair" and state.get("candidate") and not state.get("candidate_renders"):
                # The only available image is the original. Preserve local
                # QA, never spend reviewer calls on it as candidate evidence.
                handoff_params = {**params, "reviewer": None, "specialist_provider": None}
            record(_handoff_stage(handoff_params, state, renders, run_dir,
                                 str(run_dir / "handoff-bundle")))
    # -- remeasure (repair mode, static re-review of the candidate) -----
    if mode != "repair":
        record(_stage("remeasure", "not_run",
                      reason=f"{mode} mode stops before remeasure"))
    elif not state.get("candidate"):
        record(_stage("remeasure", "not_run",
                      reason="no candidate to remeasure"))
    elif not runtime and geometry_guard is not None and geometry_guard["status"] != "pass":
        # Structural write confinement is not a layout verdict. Keep the
        # actual guard evidence and prohibit static acceptance/adoption too.
        record(_stage("remeasure", geometry_guard["status"],
                      reason="source geometry regression guard refused static candidate",
                      evidence={"geometry_guard": geometry_guard}))
    else:
        from vqs.pipeline import review_report

        entry = adopted_record("remeasure")
        if entry is None:
            again = review_report(
                report_dir=state["candidate"],
                config=state.get("config"), run_root=run_root,
                run_id=_child_id(rid, "remeasure"), _result_bind_subject=True)
            state["quality_after"] = again["verdict"]
            state["remeasure_findings"] = again.get("findings", [])
            state["visual_qa_after"] = _static_visual_qa(state["candidate"])
            if again["verdict"] == "blocked":
                record(_stage("remeasure", "blocked",
                              "; ".join(again["blocked_reasons"])
                              or "remeasure blocked",
                              run_id=again.get("run_id"),
                              run_dir=again.get("run_dir")))
            else:
                record(_stage("remeasure", "pass",
                              reason=(f"quality_after={again['verdict']} "
                                      "(execution only, not acceptance)"),
                              run_id=again.get("run_id"),
                              run_dir=again.get("run_dir"),
                              evidence={"verdict": again["verdict"],
                                        "findings": again.get("findings",
                                                              [])}))
        else:
            evidence = entry.get("evidence")
            state["quality_after"] = (evidence.get("verdict")
                                      if isinstance(evidence, dict)
                                      else None)
            state["remeasure_findings"] = (evidence.get("findings")
                                           if isinstance(evidence, dict)
                                           else None)
    return _finish(run_dir, rid, stages, state, mode, params["scope"],
                   run_root)


def _geometry_render_progress(params: dict, state: dict, authority: dict,
                              stages: list, run_dir: Path) -> dict[str, Any]:
    """Advisory proof of exact canvas identity, never an improvement verdict.

    Restrict the no-effect stop to a fully verified, geometry-only candidate
    and complete comparable canvas evidence from this run. Any uncertainty
    means the ordinary review path remains necessary.
    """
    from vqs.evidence import digest as file_digest
    from vqs.review.bundle import verify as verify_bundle

    result: dict[str, Any] = {
        "status": "not_applicable",
        "authority": "exact canvas identity only; no data or visual acceptance",
    }
    plan = state.get("plan") or {}
    operations = plan.get("operations") or []
    if (not operations or (state.get("geometry_guard") or {}).get("status") != "pass"
            or any(not isinstance(op, dict)
                   or op.get("type") not in ("spacing.adjust", "chart.resize")
                   or _geometry_page(op) is None
                   or op.get("path") not in (
                       ["position", "x"], ["position", "y"],
                       ["position", "width"], ["position", "height"])
                   or op.get("old") == op.get("value")
                   for op in operations)):
        return result
    touched = sorted({_geometry_page(op) for op in operations})
    result["status"] = "unavailable"
    result["affected_pages"] = touched
    try:
        # Only the baseline sealed during this run is eligible. A user-supplied
        # historical bundle cannot substitute for a passed baseline capture.
        baseline_path = Path(state["run_baseline_bundle"])
        if not baseline_path.samefile(Path(run_dir) / "baseline-bundle"):
            raise ValueError("baseline bundle is not this run's baseline")
        capture = next(entry for entry in reversed(stages)
                       if entry.get("stage") == "baseline_capture"
                       and entry.get("status") == "pass")
        ev = capture["evidence"]
        baseline = verify_bundle(str(baseline_path), report=params["report_dir"])
        if (ev["source_sha256"] != baseline["source_sha256"]
                or baseline["source_sha256"] != state.get("source_sha256")
                or authority["source_sha256"] == baseline["source_sha256"]
                or file_digest(baseline_path / "capture-manifest.json") != ev["capture_manifest_sha256"]
                or file_digest(Path(ev["renders"]) / "capture-manifest.json") != ev["capture_manifest_sha256"]):
            raise ValueError("baseline source or capture-stage binding differs")
        if (baseline["review_image_basis"] != "verified_canvas"
                or authority["review_image_basis"] != "verified_canvas"
                or baseline["lineage_status"] != "all_fresh"
                or authority["lineage_status"] != "all_fresh"):
            raise ValueError("exact current fresh canvas evidence unavailable")
        before, after = baseline["review_images"], authority["review_images"]
        if (not before or set(before) != set(after)
                or not set(touched) <= set(before)
                or any(before[page]["pixels"] != after[page]["pixels"] for page in before)):
            raise ValueError("canvas inventories or dimensions differ")
        identical = sorted(page for page in before
                           if before[page]["sha256"] == after[page]["sha256"])
        changed = sorted(set(before) - set(identical))
        result.update({
            "status": "canvas_bytes_changed" if changed else "no_visible_effect",
            "baseline_source_sha256": baseline["source_sha256"],
            "candidate_source_sha256": authority["source_sha256"],
            "baseline_bundle_sha256": baseline["bundle_sha256"],
            "candidate_bundle_sha256": authority["bundle_sha256"],
            "identical_pages": identical, "changed_pages": changed,
            "reason": ("different canvas bytes; actual improvement requires review"
                       if changed else
                       "all verified report canvases are byte-identical; geometry repair has no demonstrated visible effect"),
        })
    except (OSError, ValueError, TypeError, KeyError, StopIteration, AttributeError) as exc:
        result["reason"] = str(exc) or "missing current baseline capture evidence"
    return result


def _handoff_stage(params: dict, state: dict, renders: str,
                   run_dir: Any, out: str, *,
                   run_id: str = "coordinator",
                   stages: list | None = None) -> dict:
    """Verify capture, measure local QA, then obtain optional independent review."""
    from vqs.capture_plan import _issue_coordinator_capture_proof
    from vqs.review.bundle import pack
    from vqs.review.bundle import verify as verify_bundle
    from vqs.review.port import (
        ReviewError,
        resolve_reviewer,
        resolve_specialist_provider,
        review_bundle,
    )

    source = (state["candidate"]
              if state.get("candidate_renders") else
              params["report_dir"])
    try:
        bundle = pack(source, renders, out, params["fixer_id"])
    except (OSError, ValueError, TypeError) as exc:
        return _stage("handoff", "blocked",
                      reason=f"{type(exc).__name__}: {exc}")
    # T01 + S02: Verify actual passed capture-stage evidence BEFORE issuing an
    # in-process CoordinatorCaptureProof bound to exact manifest bytes, source,
    # PID, run/stage identity, and original capture timestamp (never defaulting
    # missing capture metadata to "now").
    effective_run_id = (
        run_id if run_id != "coordinator" else str(state.get("_run_id") or "")
    )
    effective_stages = stages if stages is not None else (state.get("_stages") or [])
    cap_stage_name = "recapture" if state.get("candidate_renders") else "baseline_capture"
    cap_stage = next(
        (e for e in reversed(effective_stages)
         if isinstance(e, dict) and e.get("stage") == cap_stage_name),
        None,
    )
    cap_ev = cap_stage.get("evidence") if (isinstance(cap_stage, dict) and isinstance(cap_stage.get("evidence"), dict)) else {}
    try:
        if not isinstance(cap_stage, dict) or cap_stage.get("status") != "pass":
            raise ValueError(f"capture stage {cap_stage_name!r} did not pass")
        if not effective_run_id.strip():
            raise ValueError("coordinator run_id missing for capture proof")
        cap_renders = cap_ev.get("renders")
        if not isinstance(cap_renders, str) or not cap_renders.strip():
            raise ValueError("capture stage evidence missing renders directory")
        try:
            same_renders = os.path.samefile(Path(cap_renders), Path(renders))
        except OSError:
            same_renders = Path(cap_renders).resolve() == Path(renders).resolve()
        if not same_renders:
            raise ValueError("handoff renders directory differs from capture stage evidence")
        cap_manifest_sha = cap_ev.get("capture_manifest_sha256")
        if not isinstance(cap_manifest_sha, str) or len(cap_manifest_sha) != 64:
            raise ValueError("capture stage evidence missing capture_manifest_sha256")
        cap_captured_utc = cap_ev.get("captured_utc")
        if not isinstance(cap_captured_utc, str) or not cap_captured_utc.strip():
            raise ValueError("capture stage evidence missing captured_utc")
        cap_pid = cap_ev.get("desktop_pid")
        if type(cap_pid) is not int or cap_pid <= 0:
            raise ValueError("capture stage evidence missing positive desktop_pid")

        authority = verify_bundle(out, report=source)
        if cap_ev.get("source_sha256") != authority["source_sha256"]:
            raise ValueError("capture stage source_sha256 differs from verified bundle")
        page_digests = {
            pid: info["sha256"]
            for pid, info in (authority.get("renders") or {}).items()
            if isinstance(info, dict) and isinstance(info.get("sha256"), str)
        }
        capture_proof = _issue_coordinator_capture_proof(
            run_id=effective_run_id,
            stage=cap_stage_name,
            renders_dir=renders,
            bundle_dir=out,
            source_sha256=authority["source_sha256"],
            bundle_sha256=authority["bundle_sha256"],
            desktop_pid=cap_pid,
            page_image_digests=page_digests,
            captured_utc=cap_captured_utc,
            expected_manifest_sha256=cap_manifest_sha,
        )
        receipt_path = Path(run_dir) / "capture-receipt.json"
        receipt_bytes = json.dumps(
            capture_proof.as_dict(), indent=2, ensure_ascii=False,
        ).encode("utf-8")
        receipt_path.write_bytes(receipt_bytes)
        capture_receipt_sha = hashlib.sha256(receipt_bytes).hexdigest()
    except (OSError, ValueError, TypeError) as exc:
        return _stage("handoff", "blocked",
                      reason=f"cannot seal run capture receipt: {exc}",
                      evidence={"bundle": out, "manifest": bundle,
                                "visual_acceptance": "blocked"})

    render_progress = (
        _geometry_render_progress(params, state, authority, effective_stages, Path(run_dir))
        if cap_stage_name == "recapture" else {"status": "not_applicable"}
    )
    no_visible_effect = render_progress["status"] == "no_visible_effect"
    # This is a conservative stop, not acceptance. Preserve candidate local
    # QA and the capture receipt; do not pay for a review of unchanged pixels.
    if no_visible_effect:
        params = {**params, "reviewer": None, "specialist_provider": None}

    # Optional review must not prevent deterministic measurement. Resolve only
    # explicitly configured ports, after capture authority is established.
    record_doc: dict[str, Any] | None = None
    review_error: str | None = None
    review_integrity_error: str | None = None
    reviewer_evidence: dict[str, Any] = {}
    specialist_provider = None
    page_port = None

    def assert_unchanged_bundle() -> None:
        current = verify_bundle(out, report=source)
        if current["bundle_sha256"] != authority["bundle_sha256"]:
            raise ValueError("review bundle changed after capture proof")

    try:
        reviewer, reviewer_id = resolve_reviewer(params.get("reviewer"))
    except Exception as exc:  # noqa: BLE001 - optional adapter boundary; fail closed
        # A configured Python adapter may fail during import/initialization.
        # Do not let optional adapter errors discard eligible local QA.
        review_error = f"reviewer refused: {type(exc).__name__}: {exc}"
    else:
        if reviewer is None:
            review_error = (
                "geometry candidate has no demonstrated visible effect; "
                "inspect the candidate reload/capture or choose a different repair"
                if no_visible_effect else
                "no reviewer capability: visual acceptance blocked; "
                "pass an explicit reviewer provider (--reviewer) or "
                "use vqs request-review as a debugging escape hatch"
            )
        else:
            assert reviewer_id is not None
            reviewer_evidence["reviewer"] = reviewer_id
            try:
                specialist_provider = resolve_specialist_provider(params.get("specialist_provider"))
            except Exception as exc:  # noqa: BLE001 - optional adapter boundary; fail closed
                review_error = f"specialist_provider refused: {type(exc).__name__}: {exc}"
            else:
                class _SealingPageReviewer:
                    """Invoke the bound port once, after local measurements, and seal its record."""

                    def __init__(self) -> None:
                        rev_mode = getattr(reviewer, "mode", None)
                        if rev_mode in ("page_composition", "legacy"):
                            self.mode = rev_mode

                    def review(self, bundle_dir: str) -> dict[str, Any]:
                        nonlocal record_doc, review_error, review_integrity_error
                        try:
                            doc = review_bundle(
                                bundle_dir=bundle_dir, reviewer=reviewer,
                                reviewer_id=reviewer_id, fixer_id=params["fixer_id"])
                            if doc["visual"] == "blocked":
                                raise ReviewError("reviewer could not evaluate the renders")
                        except ReviewError as exc:
                            review_error = f"reviewer refused: {exc}"
                            try:
                                assert_unchanged_bundle()
                            except (OSError, ValueError, TypeError, KeyError) as integrity_exc:
                                review_integrity_error = f"review evidence changed: {integrity_exc}"
                            raise
                        # The port ran after capture proof. Recheck the exact
                        # bundle/source before sealing any observation or allowing
                        # further specialist calls.
                        try:
                            assert_unchanged_bundle()
                        except (OSError, ValueError, TypeError, KeyError) as exc:
                            review_integrity_error = f"review evidence changed: {exc}"
                            raise ReviewError(review_integrity_error) from exc
                        try:
                            reviewer_bytes = json.dumps(
                                doc, indent=2, ensure_ascii=False, default=str,
                            ).encode("utf-8")
                            (Path(run_dir) / "reviewer.json").write_bytes(reviewer_bytes)
                        except OSError as exc:
                            review_error = f"cannot persist reviewer evidence: {exc}"
                            raise ReviewError(review_error) from exc
                        reviewer_evidence.update({
                            "reviewer_evidence": "reviewer.json",
                            "reviewer_sha256": hashlib.sha256(reviewer_bytes).hexdigest(),
                        })
                        record_doc = doc
                        return {"observations": list(doc["observations"])}

                try:
                    page_port = _SealingPageReviewer()
                except Exception as exc:  # noqa: BLE001 - optional adapter boundary; fail closed
                    review_error = f"reviewer refused: {type(exc).__name__}: {exc}"
                    specialist_provider = None

    # S01 + S03 + T01 + T02: the same authoritative QA gate, even without
    # a reviewer. Missing review/coverage still blocks formal acceptance.
    try:
        from vqs.visual.qa_orchestrator import run_visual_qa

        measurement_work: dict[str, int] = {}
        qa_result = run_visual_qa(
            source,
            bundle_dir=out,
            baseline_bundle=state.get("run_baseline_bundle") or params.get("baseline_bundle"),
            capture_receipt=capture_proof,
            provider=specialist_provider,
            page_reviewer=page_port,
            _require_page_sweep_for_specialists=True,
            _measurement_work=measurement_work,
            cache_path=str(Path(run_dir) / "review-cache.json"),
            allow_unresolved_model=True,
            _capture_binding={
                "run_id": effective_run_id,
                "stage": cap_stage_name,
                "capture_manifest_sha256": cap_manifest_sha,
                "desktop_pid": cap_pid,
            },
        )
        if review_integrity_error is not None:
            raise ValueError(review_integrity_error)
        if specialist_provider is not None and record_doc is not None:
            assert_unchanged_bundle()
        qa_path = Path(run_dir) / "visual-qa.json"
        qa_bytes = json.dumps(
            qa_result, indent=2, ensure_ascii=False, default=str,
        ).encode("utf-8")
        qa_path.write_bytes(qa_bytes)
        qa_sha = hashlib.sha256(qa_bytes).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, LookupError, ArithmeticError) as exc:
        err_summary = {"status": "blocked", "reason": f"{type(exc).__name__}: {exc}"}
        state["visual_qa_runtime"] = err_summary
        return _stage("handoff", "blocked",
                      reason=f"intelligent visual QA failed: {type(exc).__name__}: {exc}",
                      evidence={"bundle": out, "manifest": bundle,
                                **reviewer_evidence,
                                "capture_receipt_sha256": capture_receipt_sha,
                                "visual_acceptance": "blocked",
                                "visual_qa": err_summary})

    unified = qa_result.get("unified_findings") or {}
    cov = qa_result.get("coverage") or {}
    qa_visual = cov.get("visual_acceptance", "blocked")
    qa_status = qa_result.get("status", "blocked")
    qa_finding_keys = sorted({
        f"visual_qa:{f['finding_key']}"
        for f in (unified.get("findings") or [])
        if isinstance(f, dict)
        and isinstance(f.get("finding_key"), str)
        and f.get("severity") in ("fail", "blocked", "review")
    })
    visual_qa_summary: dict[str, Any] = {
        "visual_qa_evidence": "visual-qa.json",
        "visual_qa_sha256": qa_sha,
        "capture_receipt_sha256": capture_receipt_sha,
        "status": qa_status,
        "static_status": qa_result.get("static_status"),
        "unified_status": unified.get("status"),
        "unified_finding_count": unified.get("deduplicated_count", 0),
        "suspect_count": len((qa_result.get("suspect_routing") or {}).get("tasks", [])),
        "executed_stages": cov.get("executed_stages", []),
        "blocked_stages": cov.get("blocked_stages", []),
        "mandatory_missing": cov.get("mandatory_missing", []),
        "bundle_evidence_mode": cov.get("bundle_evidence_mode"),
        "subject": "candidate" if cap_stage_name == "recapture" else "baseline",
        "visual_acceptance": qa_visual,
        "review_cache_stats": qa_result.get("review_cache_stats"),
        "pixel_measurement_work": measurement_work,
        "render_progress": render_progress,
    }
    state["visual_qa_runtime"] = visual_qa_summary

    blocked_parts = [
        f"{b.get('stage')}: {b.get('reason')}"
        for b in (cov.get("blocked_stages") or [])
        if isinstance(b, dict)
    ] + [
        f"{m.get('stage')}: {m.get('reason')}"
        for m in (cov.get("mandatory_missing") or [])
        if isinstance(m, dict)
    ]
    if record_doc is None:
        blocked_parts.insert(0, review_error or "reviewer evidence unavailable")
    has_blocked_finding = any(
        isinstance(f, dict) and f.get("severity") == "blocked"
        for f in (unified.get("findings") or [])
    )
    spec_ev = qa_result.get("specialist_evidence") or {}
    has_specialist_block = (
        (isinstance(spec_ev.get("blocked_tasks"), int) and spec_ev["blocked_tasks"] > 0)
        or (isinstance(spec_ev.get("skipped_by_budget"), int) and spec_ev["skipped_by_budget"] > 0)
    )
    if (record_doc is None
            or qa_visual == "blocked"
            or qa_status == "blocked"
            or unified.get("status") == "blocked"
            or has_blocked_finding
            or has_specialist_block
            or blocked_parts):
        qa_block_reason = (
            "; ".join(blocked_parts)
            if blocked_parts
            else "intelligent visual QA blocked or incomplete; see visual-qa.json"
        )
        return _stage("handoff", "blocked",
                      reason=qa_block_reason,
                      evidence={"bundle": out, "manifest": bundle,
                                **reviewer_evidence,
                                "capture_receipt_sha256": capture_receipt_sha,
                                **({"observations": record_doc["observations"]}
                                   if record_doc is not None else {}),
                                "visual_acceptance": "blocked",
                                "visual_qa": visual_qa_summary,
                                "visual_qa_findings": qa_finding_keys})

    effective_visual = (
        "pass"
        if (record_doc["visual"] == "pass" and qa_visual == "pass" and unified.get("status") == "clean")
        else "fail"
    )
    return _stage("handoff", "pass", evidence={
        "bundle": out, "manifest": bundle, **reviewer_evidence,
        "capture_receipt_sha256": capture_receipt_sha,
        "observations": record_doc["observations"],
        "geometry_calibration": record_doc.get("geometry_calibration",
                                               "unknown"),
        "visual_acceptance": effective_visual,
        "visual_qa": visual_qa_summary,
        "visual_qa_findings": qa_finding_keys})


def _answer_regression(params: dict, state: dict, run_dir: Any) -> dict:
    """Refuse legacy answer evidence lacking independent source binding."""
    try:
        baseline = json.loads(Path(state["answers_path"]).read_text(
            encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return _stage("answer_regression", "blocked",
                      reason=f"baseline answers unreadable: {exc}")
    questions = (baseline.get("questions")
                 if isinstance(baseline, dict) else None)
    if not isinstance(questions, dict) or not questions:
        return _stage("answer_regression", "blocked",
                      reason="baseline answers hold no nonempty questions map")
    for qid, item in questions.items():
        if (not isinstance(qid, str) or not qid.strip()
                or not isinstance(item, dict) or item.get("verdict") != "observed"
                or not isinstance(item.get("dax"), str) or not item["dax"].strip()
                or not isinstance(item.get("scope"), dict)
                or not isinstance(item.get("rows"), list) or not item["rows"]
                or any(not isinstance(row, dict) for row in item["rows"])):
            return _stage("answer_regression", "blocked",
                          reason="baseline answer questions are incomplete or malformed")
    # The old artifact has no trusted source/PID/model binding. Even a
    # syntactically valid answer and matching rows are not enough to query
    # another model or certify a regression. Re-enable only with a reviewed
    # source-bound evidence producer (issue #131).
    return _stage("answer_regression", "blocked",
                  reason="baseline and candidate model/source binding is "
                         "unproven; reviewed data evidence is required (issue #131)")


def _finding_states(findings: Any) -> tuple[dict[str, str], bool]:
    """Map check id to status; complete only for a well-formed list."""
    if not isinstance(findings, list):
        return {}, False
    states: dict[str, str] = {}
    for item in findings:
        if not isinstance(item, dict):
            return {}, False
        check, status = item.get("check"), item.get("status")
        if not isinstance(check, str) or not isinstance(status, str):
            return {}, False
        states[check] = status
    return states, True


def _reconcile_quality(before: Any, after: Any) -> dict[str, Any]:
    """Reconcile quality findings across remeasure (pure, P0-U5).

    resolved = failing before and passing after; remaining = still
    failing; new = proven pass before and failing after (strict
    regressions only — unevaluated checks never count as new). When
    either side is missing or malformed the lists stay empty and
    complete is False: unknown quality is reported, never zeroed.
    """
    before_states, before_ok = _finding_states(before)
    after_states, after_ok = _finding_states(after)
    if not (before_ok and after_ok):
        return {"resolved": [], "remaining": [], "new": [],
                "complete": False}
    if after_states == {} and before_states != {}:
        return {"resolved": [], "remaining": [], "new": [],
                "complete": False}
    before_fail = {check for check, status in before_states.items()
                   if status == "fail"}
    after_fail = {check for check, status in after_states.items()
                  if status == "fail"}
    after_pass = {check for check, status in after_states.items()
                  if status == "pass"}
    before_pass = {check for check, status in before_states.items()
                   if status == "pass"}
    return {"resolved": sorted(before_fail & after_pass),
            "remaining": sorted(after_fail),
            "new": sorted(after_fail & before_pass),
            "complete": True}


def _failing_checks(findings: Any) -> set[str]:
    states, _complete = _finding_states(findings)
    return {check for check, status in states.items() if status == "fail"}


def _forged_owner_proofs(plan: Any) -> list[str]:
    """Owner-decision proofs in a hand-written plan, which cannot exist.

    ``owner-decision:<id>:<option>`` is minted by ``decisions.annotate``
    for a sealed, source-bound question and only ever reaches the
    executor through ``--decisions``. ``--plan`` and ``--decisions`` are
    mutually exclusive, so a plan file carrying that marker is asserting
    an owner authority no sealed answer backs — the string prefix alone
    is not authority (AGENTS.md: agents never choose an option or waiver
    themselves).
    """
    from vqs.repair.recipes import OWNER_DECISION_PROOF

    if not isinstance(plan, dict):
        return []
    operations = plan.get("operations")
    if not isinstance(operations, list):
        return []
    forged = []
    for index, op in enumerate(operations):
        if not isinstance(op, dict):
            continue
        proof = op.get("proof")
        if isinstance(proof, str) and proof.startswith(OWNER_DECISION_PROOF):
            forged.append(f"operations[{index}].proof={proof!r}")
    return forged


def _unwaivable_checks(findings: Any) -> set[str]:
    """Checks whose evidence is missing, so no waiver may clear them.

    AGENTS.md: missing evidence (``blocked``/``unknown``/``unsupported``)
    is never waivable, and blocked/unknown never pass. ``run_check``
    reports ``fail`` whenever any check fails, which masks a co-existing
    ``blocked`` finding in the verdict, so the waiver path must look at
    the findings themselves rather than at the verdict.
    """
    states, _complete = _finding_states(findings)
    return {check for check, status in states.items()
            if status not in ("pass", "fail")}


def _waived(state: dict, findings: Any, facts: Any) -> list[str]:
    """Failing checks fully covered by recorded owner waivers."""
    subjects = state.get("waived_subjects")
    if not subjects:
        return []
    from vqs.repair.decisions import waived_checks

    return waived_checks(findings, facts, subjects)


def _all_failures_waived(state: dict, findings: Any, facts: Any) -> bool:
    failing = _failing_checks(findings)
    return bool(failing) and failing <= set(_waived(state, findings, facts))


def _candidate_status(stages: list) -> dict[str, Any]:
    """Candidate lifecycle from the stage ledger (pure, P0-U5)."""
    by_stage = {entry["stage"]: entry for entry in stages
                if isinstance(entry, dict)
                and isinstance(entry.get("stage"), str)}
    repair = by_stage.get("repair")
    if repair is None or repair.get("status") == "not_run":
        return {"status": "none", "run_id": None, "candidate": None}
    evidence = repair.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    status = repair.get("status")
    if status == "blocked":
        return {"status": "blocked", "run_id": repair.get("run_id"),
                "candidate": evidence.get("candidate")}
    if status == "fail":
        return {"status": "failed", "run_id": repair.get("run_id"),
                "candidate": evidence.get("candidate")}
    verify = by_stage.get("verify")
    verify_status = (verify.get("status") if isinstance(verify, dict)
                     else "not_run")
    if verify_status == "pass":
        return {"status": "verified", "run_id": repair.get("run_id"),
                "candidate": evidence.get("candidate")}
    if verify_status == "fail":
        return {"status": "failed-verification",
                "run_id": repair.get("run_id"),
                "candidate": evidence.get("candidate")}
    return {"status": "applied-unverified",
            "run_id": repair.get("run_id"),
            "candidate": evidence.get("candidate")}


OUTCOMES = ("accepted", "accepted_with_waivers", "proposal_ready",
            "improved_not_accepted",
            "not_accepted", "regressed", "no_safe_fix", "blocked",
            "failed")


def _candidate_source_sha256(state: dict) -> str | None:
    """Sealed candidate source digest for the open precondition."""
    direct = state.get("candidate_source")
    if isinstance(direct, str) and direct:
        return direct
    repair_dir = state.get("repair_dir")
    if isinstance(repair_dir, str) and repair_dir:
        try:
            doc = json.loads(Path(repair_dir, "repairs.json").read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            return None
        digest = doc.get("source_sha256")
        return digest if isinstance(digest, str) and digest else None
    return None


def _reviewer_authority(scope: str, handoff_evidence: dict,
                        visual_acceptance: dict) -> dict[str, Any]:
    """Reviewer authority for the requested scope (pure).

    A local reviewer port seals perceptual evidence for whole-page
    review, which desktop scope accepts as local policy. Release
    scope needs a trusted reviewer authority bound to the exact
    run — and no trusted release reviewer mechanism exists yet —
    so release authority stays blocked even when local
    observations are clean. Static scope has no visual evidence.
    """
    if scope == "release":
        return {"status": "blocked",
                "authority": "none",
                "reason": ("no trusted release reviewer configured; "
                           "local perceptual observations are sealed "
                           "evidence, not release authority"),
                "reviewer": handoff_evidence.get("reviewer")}
    if scope == "desktop":
        return {"status": visual_acceptance.get("status"),
                "authority": "local-visual-only",
                "reason": ("local reviewer observations accepted as "
                           "desktop-scope policy; not release "
                           "authority"),
                "reviewer": handoff_evidence.get("reviewer")}
    return {"status": "not_run",
            "authority": "none",
            "reason": "static scope requests no visual evidence",
            "reviewer": None}


def _acceptance(mode: str, *, review_verdict: Any, quality_after: Any,
                candidates: int, regression_failed: bool,
                visual: str = "not_run", runtime: bool = False,
                scope: str = "static",
                authority: str = "not_run") -> bool:
    """The requested acceptance scope actually passed (pure, P0-U5/U6).

    review asks "is the report good"; propose asks "produce safe fixes"
    (a clean report needs none); repair asks "fix the report" (the
    remeasured candidate meets the bar with no same-task regression).
    Runtime scopes additionally require visual acceptance from the
    reviewer port; a static run has no visual evidence to accept.
    Release scope additionally requires a trusted reviewer authority:
    without one, release acceptance is impossible however clean the
    local observations look.
    """
    if scope == "release" and authority != "pass":
        return False
    visual_ok = visual in ("pass", "not_run")
    if mode == "review":
        return review_verdict == "pass" and visual_ok
    if mode == "propose":
        return (review_verdict == "pass" or candidates > 0) and visual_ok
    if visual == "not_run":
        visual_ok = not runtime
    return (quality_after == "pass" and not regression_failed and visual_ok)


def _decide_outcome(*, mode: str, execution: str, acceptance: bool,
                    resolved: list, new: list,
                    candidates: int,
                    review_verdict: Any = None) -> str:
    """Outcome name from execution, acceptance, and quality delta.

    A propose run that produced safe fixes for a still-failing report
    is workflow success, not report acceptance: it reports
    proposal_ready instead of accepted.
    """
    if execution == "blocked":
        return "blocked"
    if execution == "fail":
        return "failed"
    if acceptance:
        if mode == "propose" and candidates > 0:
            return "proposal_ready"
        return "accepted"
    if new:
        return "regressed"
    if resolved:
        return "improved_not_accepted"
    if mode == "propose" and candidates == 0:
        return "no_safe_fix"
    return "not_accepted"


def _next_actions(verdict: str, rid: str, scope: str,
                  summary: dict) -> list[str]:
    """Operator guidance for the coordinator outcome (P0-U5)."""
    outcome = summary.get("outcome", "")
    if verdict == "pass":
        if outcome == "proposal_ready":
            return ["source-bound candidate plan ready; no edits or native acceptance"]
        actions = [("acceptance scope passed; sealed evidence supports the "
                    "verdict")]
        if scope in RUNTIME_SCOPES:
            actions.append("hand the sealed bundle to the independent "
                           "reviewer (fixer/reviewer separation holds)")
        return actions
    triage = summary.get("repair_triage", {})
    if verdict == "blocked":
        if triage.get("status") == "no_safe_candidate":
            actions = ["no safe automatic edit was source-proven"]
            if triage.get("decisions"):
                actions.append(f"run `vqs decisions template --run-id {rid}` with the same "
                               "--run-root, collect owner choices and re-run with --decisions")
            if triage.get("evidence_blockers"):
                actions.append("collect the measurements listed in repair_triage.evidence_blockers")
            return actions
        return [(f"resolve blocked stage(s): "
                 f"{', '.join(summary['blocked_stages'])}"),
                f"resume with vqs run --resume-from {rid}"]
    if outcome == "regressed":
        return [(f"new regressions introduced: "
                 f"{', '.join(summary['new_regressions'])}; roll back to the "
                 "sealed candidate state and re-repair")]
    if outcome == "improved_not_accepted":
        return [(f"remaining findings need owner decisions or another "
                 f"repair round: {', '.join(summary['remaining_findings'])}"),
                "execution pass is never quality acceptance"]
    if outcome == "no_safe_fix":
        return [("no finding admits a source-provable safe fix; owner "
                 "decision required")]
    if outcome == "not_accepted":
        qa = summary.get("visual_qa") or {}
        before = qa.get("static") or {}
        after = qa.get("after_repair") or {}
        guard = qa.get("geometry_guard") or {}
        if (guard.get("status") == "pass"
                and isinstance(before.get("spacing_finding_count"), int)
                and isinstance(after.get("spacing_finding_count"), int)
                and after["spacing_finding_count"] < before["spacing_finding_count"]):
            return ["source spacing findings decreased; candidate is not accepted",
                    "resolve remaining owner decisions or evidence blockers before promotion"]
        return ["quality findings remain; inspect repair_triage and measured evidence"]
    return [(f"address failed stage(s): "
              f"{', '.join(summary['failed_stages'])}")]


def _finish(run_dir: Any, rid: str, stages: list, state: dict,
            mode: str, scope: str, run_root: str) -> dict:
    """Seal the ledger and return the vqs.run envelope; never raises."""
    from vqs.pipeline import _envelope
    from vqs.result_store import prepare, publish
    from vqs.run_store import append_event

    after_findings = state.get("remeasure_findings")
    if after_findings is None:
        after_findings = state.get("review_findings")
    reconcile = _reconcile_quality(state.get("review_findings"),
                                   after_findings)
    after_facts = state.get("merged")
    if state.get("waived_subjects") and state.get("remeasure_findings") is not None \
            and state.get("candidate"):
        try:
            from vqs.pipeline import merge_review_facts
            from vqs.powerbi.measure import measure_report

            after_facts = merge_review_facts(
                measure_report(str(state["candidate"])),
                state.get("config") or {})
        except (OSError, ValueError, TypeError, KeyError):
            after_facts = None
    waived = _waived(state, after_findings, after_facts)
    failing_after = _failing_checks(after_findings)
    unwaivable = _unwaivable_checks(after_findings)
    waivers_cover = bool(failing_after) and failing_after <= set(waived)
    # Owner waivers may clear demonstrated failures, never missing
    # evidence. A run whose only remaining obstacle is blocked/unknown
    # evidence is blocked, not accepted.
    waivers_need_evidence = waivers_cover and bool(unwaivable)
    if waivers_need_evidence:
        waivers_cover = False
    reconcile["remaining"] = [check for check in reconcile["remaining"]
                              if check not in waived]
    candidate_state = _candidate_status(stages)
    propose_entry = next((entry for entry in stages
                          if isinstance(entry, dict)
                          and entry.get("stage") == "propose"), {})
    propose_evidence = (propose_entry.get("evidence")
                        if isinstance(propose_entry, dict) else None)
    questions, evidence_blockers = partition_decisions(
        propose_evidence.get("decisions", []) if isinstance(propose_evidence, dict) else [])
    deferred_ids = state.get("deferred_ids", [])
    proposed = (propose_evidence.get("candidates")
                if isinstance(propose_evidence, dict) else [])
    candidate_count = len(proposed) if isinstance(proposed, list) else 0
    regression_failed = any(
        isinstance(entry, dict) and entry.get("stage") == "answer_regression"
        and entry.get("status") == "fail" for entry in stages)
    handoff = next((entry for entry in stages
                    if isinstance(entry, dict)
                    and entry.get("stage") == "handoff"), {})
    handoff = handoff if isinstance(handoff, dict) else {}
    handoff_evidence = (handoff.get("evidence")
                        if isinstance(handoff.get("evidence"), dict) else {})
    if handoff.get("status") == "pass":
        visual_acceptance = {
            "status": ("pass"
                       if handoff_evidence.get("visual_acceptance") == "pass"
                       else "fail"),
            "reason": ("authoritative visual QA and reviewer observations evaluate cleanly"
                       if handoff_evidence.get("visual_acceptance") == "pass"
                       else "authoritative visual QA or reviewer observations report visual findings"),
            "reviewer": handoff_evidence.get("reviewer")}
        reviewer_fails = [
            f"reviewer:{item.get('page_id')}:{item.get('check')}"
            for item in handoff_evidence.get("observations", [])
            if isinstance(item, dict) and item.get("verdict") == "fail"]
        qa_fails = [
            key for key in handoff_evidence.get("visual_qa_findings", [])
            if isinstance(key, str) and key]
    elif handoff.get("status") == "blocked":
        visual_acceptance = {
            "status": "blocked",
            "reason": handoff.get("reason", "handoff blocked"),
            "reviewer": handoff_evidence.get("reviewer")}
        reviewer_fails = []
        qa_fails = [
            key for key in handoff_evidence.get("visual_qa_findings", [])
            if isinstance(key, str) and key]
    else:
        visual_acceptance = {
            "status": "not_run",
            "reason": "static scope requests no visual evidence",
            "reviewer": None}
        reviewer_fails = []
        qa_fails = []
    reconcile["remaining"] = sorted(set(reconcile["remaining"])
                                    | set(reviewer_fails)
                                    | set(qa_fails))
    reviewer_authority = _reviewer_authority(
        scope, handoff_evidence, visual_acceptance)
    # Owner waivers lift a "fail" only when every failing check is fully
    # waived; blocked/unknown evidence is never waivable.
    review_effective = state.get("review_verdict")
    quality_effective = state.get("quality_after")
    if waivers_cover:
        if quality_effective == "fail":
            quality_effective = "pass"
        if review_effective == "fail" and after_findings is state.get(
                "review_findings"):
            review_effective = "pass"
    acceptance = _acceptance(
        mode, review_verdict=review_effective,
        quality_after=quality_effective,
        candidates=candidate_count, regression_failed=regression_failed,
        visual=visual_acceptance["status"],
        runtime=scope in RUNTIME_SCOPES, scope=scope,
        authority=str(reviewer_authority.get("status")))
    acceptance = (acceptance and not evidence_blockers and not deferred_ids
                  and not state.get("held_repair_operations")
                  and not any(entry["status"] in ("fail", "blocked") for entry in stages))
    summary = {
        "mode": mode, "scope": scope,
        "review_verdict": state.get("review_verdict"),
        "quality_before": state.get("review_verdict"),
        "quality_after": state.get("quality_after"),
        "resolved_findings": reconcile["resolved"],
        "remaining_findings": reconcile["remaining"],
        "new_regressions": reconcile["new"],
        "findings_complete": reconcile["complete"],
        "candidates_proposed": candidate_count,
        "candidate_status": candidate_state,
        # Structured agent handoff instead of an opaque "run propose" loop.
        # This is advisory evidence; decisions cannot authorize a source edit.
        "repair_triage": {
            "status": ("no_safe_candidate" if state.get("no_safe_fix")
                       else "owner_plan_supplied"
                       if state.get("owner_plan_supplied")
                       else "owner_decisions_applied"
                       if state.get("owner_decisions_applied")
                       else "candidates_available" if candidate_count
                       else "not_requested"),
            "decisions": [public_view(item) for item in questions],
            "decision_groups": typography_groups(questions),
            "evidence_blockers": evidence_blockers,
            "deferred_ids": deferred_ids,
            "held_operations": list(state.get("held_repair_operations") or []),
            # Ids in "decisions" bind to this reviewed revision. Answer
            # them with `vqs decisions template` + `--decisions FILE`.
            "decision_source_sha256": (
                state.get("decision_source_sha256")
                or (propose_evidence.get("source_sha256")
                    if isinstance(propose_evidence, dict) else None)),
            "requires_proven_fix_or_owner_plan": bool(state.get("no_safe_fix")),
            "promotion_performed": False,
        },
        "promotion_status": {
            "status": "not-performed",
            "reason": ("the coordinator never promotes; promotion is "
                       "owner-explicit via vqs.promote after independent "
                       "acceptance")},
        "visual_acceptance": visual_acceptance,
        "visual_qa": {
            "static": state.get("visual_qa_static"),
            "runtime": state.get("visual_qa_runtime"),
            "after_repair": state.get("visual_qa_after"),
            "geometry_guard": state.get("geometry_guard"),
        },
        "reviewer_authority": reviewer_authority,
        "blocked_stages": [entry["stage"] for entry in stages
                           if entry["status"] == "blocked"],
        "failed_stages": [entry["stage"] for entry in stages
                          if entry["status"] == "fail"],
        "child_runs": {entry["stage"]: {"run_id": entry.get("run_id"),
                                        "run_dir": entry.get("run_dir")}
                       for entry in stages if entry.get("run_id")},
        "candidate": state.get("candidate"),
        "waived_findings": waived,
        "unwaivable_findings": sorted(unwaivable),
        "owner_decisions": ({
            "owner": state["answers"]["owner"],
            "answers_sha256": state["answers"]["sha256"],
            "answered": state.get("answered", []),
            "waived_subjects": state.get("waived_subjects", []),
            "authority": ("owner decision for a disposable candidate and "
                          "scoped waivers; not G2/G4 review or G6 "
                          "promotion")} if state.get("answers") else None),
        "acceptance": acceptance,
        "note": ("stages describe execution; outcome and acceptance "
                 "describe report quality. Envelope pass requires the "
                 "requested acceptance scope to pass; a stage pass never "
                 "implies quality acceptance")}

    # -- summary (always recorded) --------------------------------------
    terminal = [entry for entry in stages
                if entry["status"] in ("fail", "blocked")]
    if any(entry["status"] == "fail" for entry in terminal):
        execution = "fail"
    elif terminal:
        execution = "blocked"
    else:
        execution = "pass"
    outcome = _decide_outcome(
        mode=mode, execution=execution, acceptance=acceptance,
        resolved=reconcile["resolved"], new=reconcile["new"],
        candidates=candidate_count,
        review_verdict=review_effective)
    if outcome == "accepted" and waivers_cover:
        outcome = "accepted_with_waivers"
    summary["outcome"] = outcome
    verdict = "pass" if (execution == "pass" and acceptance) else execution
    if execution == "pass" and not acceptance:
        verdict = "fail"
    # Every demonstrated failure is waived, but evidence is still
    # missing: report the honest blocked verdict instead of a failure
    # the owner already answered for.
    evidence_reason = ""
    if waivers_need_evidence:
        verdict = "blocked"
        evidence_reason = ("owner waivers cover every failing check, but "
                           "evidence is missing and is never waivable: "
                           + ", ".join(sorted(unwaivable)))
        summary["blocked_reason"] = evidence_reason
    try:
        parts, receipt_problems = prepare(
            run_dir, stages, candidate=state.get("candidate"), plan=state.get("plan"),
            verified=state.get("verified", False), start=state["start"])
    except (OSError, ValueError) as exc:
        parts = None
        receipt_problems = [f"run evidence could not be verified: {exc}"]
    if receipt_problems:
        verdict, outcome, acceptance = "blocked", "blocked", False
        evidence_reason = "; ".join(receipt_problems)
        summary.update(outcome=outcome, acceptance=False, blocked_reason=evidence_reason)
        if state.get("candidate"):
            summary["candidate_status"] = {"status": "blocked", "reason": evidence_reason}
    record = _stage("summary", verdict,
                    reason=(f"outcome={outcome}; "
                            + (evidence_reason
                               or "; ".join(summary["blocked_stages"]
                                            + summary["failed_stages"])
                               or f"{mode}/{scope} workflow {verdict}")),
                    evidence={"summary": summary["blocked_stages"],
                              "outcome": outcome})
    stages.append(record)
    append_event(run_dir, {"kind": "stage", **record})
    findings = [{"check": f"stage:{entry['stage']}",
                 "status": entry["status"],
                 "detail": {key: value for key, value in entry.items()
                            if key != "stage"}}
                for entry in stages if entry["status"] != "not_run"]
    findings.append({"check": "outcome", "status": verdict,
                     "detail": {"outcome": outcome,
                                "acceptance": acceptance}})
    coverage = state.get("review_coverage", {})
    envelope = _envelope(
        TOOL_ID, verdict, run_id=rid, run_dir=str(run_dir), scope=scope,
        coverage=coverage if isinstance(coverage, dict) else {},
        findings=findings,
        evidence=[{"kind": "stage_ledger", "run_id": rid,
                   "stages": len(stages)}],
        blocked_reasons=[f"{entry['stage']}: {entry.get('reason', '')}"
                         for entry in stages
                         if entry["status"] == "blocked"],
        next_actions=_next_actions(verdict, rid, scope, summary),
        provenance={"coordinator_run_id": rid},
        extra={"stages": stages, "summary": summary,
               "plan": state.get("plan"),
               "review_verdict": state.get("review_verdict"),
               "quality_after": state.get("quality_after"),
               "outcome": outcome})
    return envelope if parts is None else publish(run_dir, envelope, parts)
