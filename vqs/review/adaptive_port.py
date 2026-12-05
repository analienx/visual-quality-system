"""Backward-compatible ReviewPort over verified P1 crop sidecars.

This initial P2 port targets cards and matrices. Every page also receives
an explicit BLOCKED coverage observation because generic page-sweep, map,
interactive and semantic audits have not run; no specialist-only review
can accidentally certify an entire report as PASS.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from ..visual.regions import RegionError, verify_regions
from .bundle import verify as verify_bundle
from .cache import ReviewDeduplicationCache, review_cache_key, specialist_prompt_sha256
from .contracts import SpecialistTask, validate_answer
from .port import ReviewError, review_bundle
from .specialists import specialist_by_code, specialist_for_type


def _validated_delivery(task: SpecialistTask, delivered: Any) -> tuple[dict, dict]:
    if not isinstance(delivered, dict) or set(delivered) != {"answer", "receipt"}:
        raise ReviewError("specialist provider omitted answer or runtime receipt")
    answer = validate_answer(task, delivered["answer"])
    receipt = delivered["receipt"]
    if (not isinstance(receipt, dict)
            or receipt.get("task_id") != task.task_id
            or receipt.get("model_provenance") != "provider_runtime_event"
            or receipt.get("effort") != "high"
            or not isinstance(receipt.get("actual_model"), str)
            or not receipt["actual_model"].strip()):
        raise ReviewError("specialist actual model/effort identity not attested")
    return answer, receipt


def _cacheable_answer(answer: dict) -> bool:
    # A transient or incomplete response must remain eligible for a real
    # retry on the next invocation. Never perpetuate a provider refusal.
    return all(item["verdict"] != "blocked" for item in answer.values())


def _valid_cached_delivery(task: SpecialistTask, payload: dict) -> bool:
    try:
        answer, _ = _validated_delivery(task, payload)
    except ReviewError:
        return False
    return _cacheable_answer(answer)


class AdaptiveVisualReviewPort:
    reviewer_id = "vqs-independent-muse-specialists-p2"

    def __init__(self, *, regions_dir: str, provider: Any,
                 max_tasks: int = 12,
                 selectors: list[tuple[str, str]] | None = None,
                 routed_tasks: list[tuple[str, str, str]] | None = None,
                 cache: ReviewDeduplicationCache | None = None,
                 page_sweep_covered: bool = False) -> None:
        if type(max_tasks) is not int or not 1 <= max_tasks <= 64:
            raise ValueError("invalid specialist call budget")
        self.regions_dir = Path(regions_dir)
        self.provider = provider
        self.max_tasks = max_tasks
        self.selectors = None if selectors is None else frozenset(selectors)
        if self.selectors is not None and not self.selectors:
            raise ValueError("empty specialist target selection")
        self.routed_tasks = list(routed_tasks) if routed_tasks is not None else None
        if self.routed_tasks is not None and not self.routed_tasks:
            raise ValueError("empty routed specialist task list")
        self.cache = cache
        self.page_sweep_covered = bool(page_sweep_covered)
        self.last_specialist_evidence: dict[str, Any] | None = None
        self.last_review_work: dict[str, int] = {}

    def review(self, bundle_dir: str) -> dict[str, Any]:
        self.last_specialist_evidence = None
        self.last_review_work = {}
        try:
            authority = verify_bundle(bundle_dir)
            proof = verify_regions(bundle_dir, str(self.regions_dir))
        except (RegionError, OSError, ValueError, KeyError, TypeError) as exc:
            raise ReviewError(f"specialist source evidence invalid: {exc}") from exc
        if authority["review_image_basis"] != "verified_canvas":
            raise ReviewError("specialist requires actual verified report-only pixels")
        regions = json.loads((self.regions_dir / "regions.json").read_text(
            encoding="utf-8"))["regions"]
        region_by_key = {(r["page_id"], r["visual_id"]): r for r in regions}
        tasks: list[tuple[SpecialistTask, dict]] = []
        if self.routed_tasks is not None:
            for page_id, visual_id, spec_code in self.routed_tasks:
                region = region_by_key.get((page_id, visual_id))
                specialist = specialist_by_code(spec_code)
                if region is None or specialist is None:
                    raise ReviewError(
                        f"routed specialist target absent or unsupported: {page_id}/{visual_id}:{spec_code}")
                task = SpecialistTask.from_verified(
                    authority=authority, region=region, specialist=specialist.code,
                    checks=specialist.checks, prompt_version=specialist.version)
                tasks.append((task, region))
        else:
            for region in regions:
                if (self.selectors is not None and
                        (region["page_id"], region["visual_id"]) not in self.selectors):
                    continue
                specialist = specialist_for_type(region["visual_type"])
                if specialist is None:
                    continue
                task = SpecialistTask.from_verified(
                    authority=authority, region=region, specialist=specialist.code,
                    checks=specialist.checks, prompt_version=specialist.version)
                tasks.append((task, region))
            if self.selectors is not None:
                selected = {(task.page_id, task.visual_id) for task, _ in tasks}
                if selected != self.selectors:
                    raise ReviewError("requested specialist target absent or unsupported")
        if not tasks:
            raise ReviewError("region sidecar has no eligible card or matrix review")
        # Preserve first occurrence / routing priority. Exact repeated task
        # identities represent one obligation, not multiple observations.
        unique: dict[str, tuple[SpecialistTask, dict]] = {}
        for task, region in tasks:
            unique.setdefault(task.task_id, (task, region))
        duplicates_removed = len(tasks) - len(unique)
        tasks = list(unique.values())
        # Preserve source order, not model-generated ranking or arbitrary filesystem order.
        original_root = Path(bundle_dir).resolve()
        region_root = self.regions_dir.resolve()
        observations: list[dict[str, Any]] = []
        evidence: list[dict[str, Any]] = []
        provider_attempts = 0
        accepted_cache_hits = 0
        cache_write_failures = 0
        cache_writable = True
        skipped_tasks: list[SpecialistTask] = []
        # The budget limits actual provider attempts, not already-proven
        # observations. Still inspect later exact cache hits after exhaustion.
        for task, region in tasks:
            image = original_root / authority["review_images"][task.page_id]["image"]
            crop = region_root / region["crop_image"]
            if (image.is_symlink() or crop.is_symlink()
                    or image.resolve().parent != original_root
                    or crop.resolve().parent != region_root):
                raise ReviewError("specialist image path escapes sealed evidence")
            cached_hit: dict[str, Any] | None = None
            requested_model = getattr(self.provider, "model", None)
            spec_obj = specialist_by_code(task.specialist)
            prompt_sha = (
                specialist_prompt_sha256(spec_obj.prompt, spec_obj.checks)
                if spec_obj is not None else None
            )
            if (self.cache is not None
                    and isinstance(requested_model, str)
                    and requested_model.strip()):
                lookup_key = review_cache_key(
                    image_sha256=task.page_image_sha256,
                    crop_sha256=task.crop_image_sha256,
                    specialist=task.specialist,
                    prompt_version=task.prompt_version,
                    prompt_sha256=prompt_sha,
                    source_sha256=task.source_sha256,
                    page_id=task.page_id,
                    visual_id=task.visual_id,
                    visual_type=task.visual_type,
                    model_id=requested_model.strip(),
                    effort="high",
                )
                cached_hit = self.cache.get(
                    lookup_key, expected_model=requested_model.strip(),
                    accept_payload=lambda payload, task=task: _valid_cached_delivery(task, payload))
            if cached_hit is not None:
                delivered = cached_hit["payload"]
                accepted_cache_hits += 1
            else:
                if provider_attempts >= self.max_tasks:
                    skipped_tasks.append(task)
                    continue
                provider_attempts += 1
                try:
                    delivered = self.provider.review_task(task, image, crop)
                except ReviewError as exc:
                    # A failed isolated task must not erase earlier valid evidence.
                    observations.append({
                        "page_id": task.page_id,
                        "check": f"specialist.{task.specialist}.{task.visual_id}.execution",
                        "verdict": "blocked",
                        "detail": {"task_id": task.task_id, "status": "provider_blocked",
                                   "reason": str(exc)},
                    })
                    evidence.append({
                        "task_id": task.task_id, "page_id": task.page_id,
                        "visual_id": task.visual_id, "specialist": task.specialist,
                        "status": "blocked_provider", "page_sha256": task.page_image_sha256,
                        "crop_sha256": task.crop_image_sha256,
                    })
                    continue
            answer, receipt = _validated_delivery(task, delivered)
            actual_model = receipt["actual_model"].strip()
            if (cached_hit is None and self.cache is not None and cache_writable
                    and _cacheable_answer(answer)):
                # Always key stored cache entries by the ACTUAL attested model,
                # never by a different requested model when the provider fell back.
                actual_key = review_cache_key(
                    image_sha256=task.page_image_sha256,
                    crop_sha256=task.crop_image_sha256,
                    specialist=task.specialist,
                    prompt_version=task.prompt_version,
                    prompt_sha256=prompt_sha,
                    source_sha256=task.source_sha256,
                    page_id=task.page_id,
                    visual_id=task.visual_id,
                    visual_type=task.visual_type,
                    model_id=actual_model,
                    effort="high",
                )
                try:
                    self.cache.put(actual_key, {"answer": delivered["answer"], "receipt": receipt})
                except (OSError, ValueError, TypeError):
                    # A cache is an optimization, not the authoritative
                    # evidence store. Keep the just-validated live answer.
                    cache_write_failures += 1
                    cache_writable = False
            evidence_entry = {
                "task_id": task.task_id, "page_id": task.page_id,
                "visual_id": task.visual_id, "source_sha256": task.source_sha256,
                "page_sha256": task.page_image_sha256,
                "crop_sha256": task.crop_image_sha256,
                "specialist": task.specialist, "prompt_version": task.prompt_version,
                "response": answer, "receipt": receipt,
            }
            if (isinstance(requested_model, str) and requested_model.strip()
                    and actual_model != requested_model.strip()):
                evidence_entry["model_mismatch_fallback"] = True
            if cached_hit is not None:
                evidence_entry["cached"] = True
                evidence_entry["cached_from_payload_sha256"] = cached_hit["cached_from_payload_sha256"]
            evidence.append(evidence_entry)
            for check, decision in answer.items():
                # A still screenshot cannot prove that scroll interaction
                # exposes all rows. Preserve raw model verdict in sidecar,
                # but never turn unexecuted interaction into visual PASS.
                needs_scroll_test = (task.specialist == "table_matrix_overflow"
                                     and check == "scroll_access"
                                     and decision["verdict"] == "pass")
                # Controlled Contoso pilots repeatedly returned a false
                # clear on a partially exposed body row. Until calibrated
                # against interaction or trustworthy human labels, never
                # promote image-only 'row_total_visibility=PASS' as proof.
                needs_row_confirmation = (
                    task.specialist == "table_matrix_overflow"
                    and check == "row_total_visibility"
                    and decision["verdict"] == "pass")
                effective_verdict = (
                    "blocked" if needs_scroll_test or needs_row_confirmation
                    else decision["verdict"])
                observations.append({
                    "page_id": task.page_id,
                    "check": f"specialist.{task.specialist}.{task.visual_id}.{check}",
                    "verdict": effective_verdict,
                    "detail": {
                        "interactive_scroll_test": (
                            "not_run" if needs_scroll_test else "not_applicable"),
                        "row_visibility_confirmation": (
                            "not_run_pilot_false_clear"
                            if needs_row_confirmation else "not_applicable"),
                        "visual_id": task.visual_id, "task_id": task.task_id,
                        "page_sha256": task.page_image_sha256,
                        "crop_sha256": task.crop_image_sha256,
                        "evidence": decision,
                        "actual_model": receipt["actual_model"],
                        "prompt_version": task.prompt_version,
                    },
                })
        for task in skipped_tasks:
            observations.append({
                "page_id": task.page_id,
                "check": f"specialist.{task.specialist}.{task.visual_id}.coverage",
                "verdict": "blocked",
                "detail": {"status": "not_run_budget", "task_id": task.task_id},
            })
        # S03: Task-specific coverage contract. When invoked standalone without a
        # whole-page composition sweep, keep emitting specialist_review_coverage=blocked
        # so narrow specialists alone never certify whole-page acceptance. When
        # paired with a verified whole-page sweep (page_sweep_covered=True), emit
        # exact requested-vs-completed task coverage per page.
        for page in authority["pages"]:
            page_requested = sum(1 for task, _ in tasks if task.page_id == page)
            page_executed = sum(1 for x in evidence if x["page_id"] == page)
            page_blocked = sum(
                1 for x in evidence
                if x["page_id"] == page and x.get("status") == "blocked_provider"
            )
            page_skipped = sum(1 for task in skipped_tasks if task.page_id == page)
            if self.page_sweep_covered:
                page_ok = (page_blocked == 0 and page_skipped == 0 and page_executed == page_requested)
                observations.append({
                    "page_id": page,
                    "check": "specialist_task_coverage",
                    "verdict": "pass" if page_ok else "blocked",
                    "detail": {
                        "status": "all_routed_tasks_completed" if page_ok else "incomplete_specialist_tasks",
                        "requested_tasks": page_requested,
                        "executed_tasks": page_executed,
                        "blocked_tasks": page_blocked,
                        "skipped_by_budget": page_skipped,
                    },
                })
            else:
                observations.append({
                    "page_id": page,
                    "check": "specialist_review_coverage",
                    "verdict": "blocked",
                    "detail": {
                        "status": "not_run_full_page_sweep_or_other_specialists",
                        "requested_tasks": page_requested,
                        "executed_tasks": page_executed,
                    },
                })
        blocked_count = sum(1 for x in evidence if x.get("status") == "blocked_provider")
        self.last_specialist_evidence = {
            "schema": "vqs.specialist-evidence/1",
            "source_sha256": authority["source_sha256"],
            "bundle_sha256": proof["bundle_sha256"],
            "page_sweep_covered": self.page_sweep_covered,
            "requested_tasks": len(tasks),
            "executed_tasks": len(evidence),
            "completed_tasks": len(evidence) - blocked_count,
            "blocked_tasks": blocked_count,
            "skipped_by_budget": len(skipped_tasks),
            "reviews": evidence,
        }
        self.last_review_work = {
            "provider_attempts": provider_attempts,
            "accepted_cache_hits": accepted_cache_hits,
            "duplicate_routes_removed": duplicates_removed,
            "budget_skips": len(skipped_tasks),
            "cache_write_failures": cache_write_failures,
        }
        return {"observations": observations}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Advisory P2 card/matrix review; never certifies release")
    parser.add_argument("bundle")
    parser.add_argument("regions")
    parser.add_argument("--model", required=True)
    parser.add_argument("--target", action="append", default=[],
                        help="Exact PBIR PAGE_ID/VISUAL_ID; repeat for pilot targets")
    parser.add_argument("--max-tasks", type=int, default=12)
    parser.add_argument("--allow-remote-images", action="store_true")
    parser.add_argument("--allow-contributor", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.allow_remote_images:
        parser.error("explicit --allow-remote-images consent required")
    from .providers.muse import MuseHighSpecialist
    previous = {key: os.environ.get(key)
                for key in ("VQS_ALLOW_VISION_UPLOAD", "VQS_ALLOW_MUSE_CONTRIBUTOR")}
    try:
        os.environ["VQS_ALLOW_VISION_UPLOAD"] = "1"
        if args.allow_contributor:
            os.environ["VQS_ALLOW_MUSE_CONTRIBUTOR"] = "1"
        provider = MuseHighSpecialist(model=args.model)
        selectors = []
        for value in args.target:
            if "/" not in value or not all(value.split("/", 1)):
                parser.error("--target requires exact PAGE_ID/VISUAL_ID")
            selectors.append(tuple(value.split("/", 1)))
        port = AdaptiveVisualReviewPort(
            regions_dir=args.regions, provider=provider,
            max_tasks=args.max_tasks, selectors=selectors or None)
        authority = verify_bundle(args.bundle)
        result = review_bundle(
            bundle_dir=args.bundle, reviewer=port,
            reviewer_id=port.reviewer_id, fixer_id=authority["fixer_id"])
        output = {"advisory": True, "release_authority": False,
                  "review": result, "specialist_evidence": port.last_specialist_evidence}
        # Never overwrite private evidence from a different run.
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(output, stream, ensure_ascii=False, indent=2)
        print(json.dumps({
            "status": "advisory_review",
            "visual": result["visual"], "tally": result["tally"],
            "executed_tasks": port.last_specialist_evidence["executed_tasks"],
            "output": str(args.out),
        }))
        return 1 if result["visual"] != "pass" else 0
    except (ReviewError, ValueError, OSError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}))
        return 2
    finally:
        for key, old in previous.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


if __name__ == "__main__":
    raise SystemExit(main())
