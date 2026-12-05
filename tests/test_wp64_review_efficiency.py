"""Exact-evidence specialist scheduling and optional-cache resilience."""
from __future__ import annotations

import json

import pytest

from tests.test_adaptive_specialists import FakeVerifiedProvider
from tests.test_visual_regions import _scene_bundle
from vqs.review.adaptive_port import AdaptiveVisualReviewPort
from vqs.review.cache import ReviewDeduplicationCache
from vqs.review.port import ReviewError
from vqs.visual.qa_orchestrator import run_visual_qa
from vqs.visual.regions import build_regions


class Provider(FakeVerifiedProvider):
    model = "fixture-only"

    def __init__(self):
        super().__init__()
        self.attempts = 0

    def review_task(self, task, page, crop):
        self.attempts += 1
        return super().review_task(task, page, crop)


@pytest.fixture
def scene(tmp_path):
    report, bundle = _scene_bundle(tmp_path)
    regions = tmp_path / "regions"
    build_regions(str(bundle), str(regions), report=str(report))
    return report, bundle, regions


def port(scene, provider, routed, cache=None, budget=1):
    return AdaptiveVisualReviewPort(
        regions_dir=str(scene[2]), provider=provider, max_tasks=budget,
        routed_tasks=[("p1", "v1", code) for code in routed],
        cache=cache, page_sweep_covered=True)


@pytest.mark.parametrize("cached_first", [True, False])
def test_cached_tasks_do_not_consume_fresh_budget(scene, cached_first):
    provider = Provider()
    cache = ReviewDeduplicationCache()
    port(scene, provider, ["padding_asymmetry"], cache).review(str(scene[1]))
    codes = ["padding_asymmetry", "text_clipping"]
    if not cached_first:
        codes.reverse()
    adapter = port(scene, provider, codes, cache)
    result = adapter.review(str(scene[1]))
    assert provider.attempts == 2  # one warmup + one fresh call
    evidence = adapter.last_specialist_evidence
    assert evidence["requested_tasks"] == evidence["executed_tasks"] == 2
    assert evidence["skipped_by_budget"] == 0
    assert sum(r.get("cached", False) for r in evidence["reviews"]) == 1
    assert next(o for o in result["observations"] if o["check"] == "specialist_task_coverage")["verdict"] == "pass"


def test_duplicate_routes_are_one_task_even_without_cache(scene):
    provider = Provider()
    adapter = port(scene, provider, ["padding_asymmetry"] * 4, budget=4)
    output = adapter.review(str(scene[1]))
    assert provider.attempts == 1
    assert adapter.last_specialist_evidence["requested_tasks"] == 1
    keys = [(o["page_id"], o["check"]) for o in output["observations"]]
    assert len(keys) == len(set(keys))


def test_refused_attempt_consumes_budget_but_later_cache_hit_survives(scene):
    cache = ReviewDeduplicationCache()
    port(scene, Provider(), ["padding_asymmetry"], cache).review(str(scene[1]))

    class Refused(Provider):
        def review_task(self, task, page, crop):
            self.attempts += 1
            raise ReviewError("refused")

    provider = Refused()
    adapter = port(scene, provider, ["text_clipping", "legibility_contrast", "padding_asymmetry"], cache)
    out = adapter.review(str(scene[1]))
    ev = adapter.last_specialist_evidence
    assert provider.attempts == 1
    assert ev["executed_tasks"] == 2 and ev["blocked_tasks"] == 1
    assert ev["skipped_by_budget"] == 1
    assert any(o["verdict"] == "blocked" for o in out["observations"])


def test_blocked_answer_is_retried_instead_of_cached(scene):
    class Transient(Provider):
        def review_task(self, task, page, crop):
            result = super().review_task(task, page, crop)
            if self.attempts == 1:
                result["answer"][task.checks[0]]["verdict"] = "blocked"
            return result
    provider = Transient()
    cache = ReviewDeduplicationCache()
    adapter = port(scene, provider, ["padding_asymmetry"], cache)
    adapter.review(str(scene[1]))
    adapter.review(str(scene[1]))
    assert provider.attempts == 2
    assert all(r["verdict"] == "pass" for r in adapter.last_specialist_evidence["reviews"][0]["response"].values())


@pytest.mark.parametrize("mutation", ["receipt", "answer", "effort", "blocked"])
def test_invalid_cached_answer_is_not_replayed(scene, tmp_path, mutation):
    path = tmp_path / "cache.json"
    provider = Provider()
    cache = ReviewDeduplicationCache(path)
    port(scene, provider, ["padding_asymmetry"], cache).review(str(scene[1]))
    doc = json.loads(path.read_text(encoding="utf-8"))
    key, entry = next(iter(doc["entries"].items()))
    payload = entry["payload"]
    if mutation == "receipt":
        payload["receipt"]["task_id"] = "0"*64
    elif mutation == "answer":
        payload["answer"] = {}
    elif mutation == "effort":
        payload["receipt"]["effort"] = "low"
    else:
        next(iter(payload["answer"].values()))["verdict"] = "blocked"
    # Valid cache checksum is not a substitute for validating task/answer.
    cache.put(key, payload)
    adapter = port(scene, provider, ["padding_asymmetry"], ReviewDeduplicationCache(path))
    adapter.review(str(scene[1]))
    assert provider.attempts == 2
    assert not adapter.last_specialist_evidence["reviews"][0].get("cached")


def test_historical_coordinator_qa_does_not_spend_vision_calls(scene):
    class Reviewer:
        calls = 0

        def review(self, _bundle):
            self.calls += 1
            raise ReviewError("must not be called for stale evidence")
    reviewer, provider = Reviewer(), Provider()
    out = run_visual_qa(scene[0], bundle_dir=scene[1], page_reviewer=reviewer,
                        provider=provider, _require_page_sweep_for_specialists=True)
    assert reviewer.calls == provider.attempts == 0
    assert out["pixel_audit"] is not None
    assert out["coverage"]["bundle_evidence_mode"] == "historical_bundle_only"
    assert out["coverage"]["visual_acceptance"] == "blocked"


def test_corrupt_optional_cache_retains_local_qa_and_fresh_review(scene, tmp_path, monkeypatch):
    cache = tmp_path / "cache.json"
    cache.write_text("{", encoding="utf-8")
    from vqs.visual import qa_orchestrator
    original = qa_orchestrator.route_suspects

    def forced(**kw):
        result = original(**kw)
        result["tasks"] = [{"page_id": "p1", "visual_id": "v1", "specialist": "padding_asymmetry",
                            "priority_severity": "review", "reasons": []}]
        return result

    monkeypatch.setattr(qa_orchestrator, "route_suspects", forced)
    provider = Provider()
    out = run_visual_qa(scene[0], bundle_dir=scene[1], provider=provider, cache_path=cache)
    assert out["pixel_audit"] is not None
    assert provider.attempts == 1
    assert out["specialist_evidence"]["executed_tasks"] == 1
    assert cache.read_text(encoding="utf-8") == "{"


def test_budgeted_warm_review_covers_eight_tasks_with_two_fresh_calls(scene):
    codes = ["padding_asymmetry", "text_clipping", "legibility_contrast",
             "chart_plot_occupancy", "broken_visual_state", "kpi_clipping",
             "occlusion_conflict", "interaction_response"]
    provider = Provider()
    cache = ReviewDeduplicationCache()
    port(scene, provider, codes[:6], cache, budget=6).review(str(scene[1]))
    assert provider.attempts == 6
    # Fresh requests intentionally appear first. Exhausting the budget
    # must not suppress the six valid cache hits later in the route.
    adapter = port(scene, provider, codes[6:] + codes[:6], cache, budget=2)
    adapter.review(str(scene[1]))
    assert provider.attempts == 8
    assert adapter.last_review_work == {
        "provider_attempts": 2, "accepted_cache_hits": 6,
        "duplicate_routes_removed": 0, "budget_skips": 0,
        "cache_write_failures": 0}
    assert adapter.last_specialist_evidence["executed_tasks"] == 8
    adapter.review(str(scene[1]))
    assert provider.attempts == 8
    assert adapter.last_review_work["accepted_cache_hits"] == 8
    assert adapter.last_review_work["provider_attempts"] == 0


def test_cache_write_failure_keeps_valid_live_answer(scene, monkeypatch):
    provider = Provider()
    cache = ReviewDeduplicationCache()

    def refuse_write(*_args):
        raise OSError("synthetic read-only cache")

    monkeypatch.setattr(cache, "put", refuse_write)
    adapter = port(scene, provider, ["padding_asymmetry", "text_clipping"], cache, budget=2)
    result = adapter.review(str(scene[1]))
    assert provider.attempts == 2
    assert adapter.last_review_work["cache_write_failures"] == 1
    assert adapter.last_specialist_evidence["completed_tasks"] == 2
    assert next(o for o in result["observations"] if o["check"] == "specialist_task_coverage")["verdict"] == "pass"


def test_current_runtime_never_imports_unsealed_disk_cache(scene, tmp_path, monkeypatch):
    from vqs.visual import qa_orchestrator
    cache_path = tmp_path / "cache.json"
    provider = Provider()
    port(scene, provider, ["padding_asymmetry"], ReviewDeduplicationCache(cache_path)).review(str(scene[1]))
    cached_bytes = cache_path.read_bytes()
    original = qa_orchestrator.route_suspects

    def forced(**kw):
        result = original(**kw)
        result["tasks"] = [{"page_id": "p1", "visual_id": "v1", "specialist": "padding_asymmetry",
                            "priority_severity": "review", "reasons": []}]
        return result

    # Synthetic branch control only, not a native capture or acceptance proof.
    monkeypatch.setattr(qa_orchestrator, "_assess_bundle_runtime_freshness",
                        lambda *_a, **_kw: ("current_runtime_fresh", []))
    monkeypatch.setattr(qa_orchestrator, "route_suspects", forced)
    result = run_visual_qa(scene[0], bundle_dir=scene[1], regions_dir=scene[2],
                           provider=provider, cache_path=cache_path)
    assert provider.attempts == 2
    assert result["review_cache_stats"]["persistent_cache_bypassed"] == 1
    assert result["review_cache_stats"]["accepted_cache_hits"] == 0
    assert cache_path.read_bytes() == cached_bytes


def test_failed_second_invocation_does_not_expose_first_evidence(scene):
    provider = Provider()
    adapter = port(scene, provider, ["padding_asymmetry"])
    adapter.review(str(scene[1]))
    assert adapter.last_specialist_evidence
    with pytest.raises(ReviewError):
        adapter.review(str(scene[1] / "missing"))
    assert adapter.last_specialist_evidence is None
    assert not adapter.last_review_work
