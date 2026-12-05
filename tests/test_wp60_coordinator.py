"""WP-60 negative controls for page-atomic coordinator plans and story evidence."""
from __future__ import annotations

import json

from tests.test_premium_preflight import _report, _write_cards
from tests.test_provider_independent_handoff import scene  # noqa: F401
from vqs import coordinator
from vqs.pbir import source_digest


def _op(page, visual, axis, old, new):
    return {"type": "spacing.adjust", "selector": {"page": page, "visual": visual},
            "path": ["position", axis], "old": old, "value": new,
            "writes": [f"definition/pages/{page}/visuals/{visual}/visual.json"]}


def _plan(*ops):
    return {"operations": list(ops), "write_targets": sorted({x for op in ops for x in op["writes"]})}


def test_verified_batch_never_partially_spliced_on_conflict():
    a, b = _op("P1", "a", "x", 10, 20), _op("P1", "b", "x", 100, 110)
    c = _op("P2", "c", "x", 10, 20)
    conflict = _op("P1", "a", "x", 10, 30)
    merged, retained, held = coordinator._merge_spacing_batch(_plan(conflict), _plan(a,b,c))
    assert merged["operations"] == [conflict,c]
    assert retained == [c]
    assert {h["selector"]["visual"] for h in held} == {"a","b"}


def test_identical_existing_member_is_reused_and_batch_remains_complete():
    a, b = _op("P1","a","x",10,20), _op("P1","b","x",100,110)
    merged, retained, held = coordinator._merge_spacing_batch(_plan(dict(a)), _plan(a,b))
    assert merged["operations"] == [a,b]
    assert retained == [a,b]
    assert not held


def test_nonconflicting_property_on_same_page_cannot_break_batch():
    a, b = _op("P1","a","x",10,20), _op("P1","b","x",100,110)
    formatting = {"type":"axis.tick_format","selector":{"page":"P1","visual":"a"},
                  "path":["visual","objects","axis"],"old":"2","value":"3","writes":a["writes"]}
    merged, retained, held = coordinator._merge_spacing_batch(_plan(formatting), _plan(a,b))
    assert merged["operations"] == [formatting,a,b]
    assert retained == [a,b]
    assert not held


def test_metadata_partition_cannot_leave_one_member_of_geometry_batch():
    a, b = _op("P1","a","x",10,20), _op("P1","b","x",100,110)
    c = _op("P2","c","x",10,20)
    merged, retained, held = coordinator._preserve_spacing_batches(_plan(b,c), [a,b,c])
    assert merged["operations"] == [c]
    assert merged["write_targets"] == c["writes"]
    assert retained == [c]
    assert [h["selector"]["visual"] for h in held] == ["b"]


def test_metadata_partition_all_held_is_not_an_empty_executable_plan():
    a, b = _op("P1","a","x",10,20), _op("P1","b","x",100,110)
    merged, retained, held = coordinator._preserve_spacing_batches(_plan(b), [a,b])
    assert merged is None and not retained
    assert held


def test_story_findings_in_static_coordinator_are_source_bound_and_advisory(tmp_path):
    report = _report(tmp_path)
    _write_cards(report, off_grid=True)
    before = source_digest(report)
    result = coordinator.run_workflow(report_dir=str(report), scope="static",
                                      run_root=str(tmp_path/"runs"))
    qa = result["summary"]["visual_qa"]["static"]["story"]
    assert qa["source_sha256"] == before
    assert qa["status"] == "findings"
    assert qa["authority"] == "source-only advisory; no acceptance or repair authority"
    assert any(x["rule"] == "spacing.peer_gutters" for x in qa["top_three"])
    assert source_digest(report) == before
    # The same audit on a changed candidate must not reuse original evidence.
    path = report / "definition/pages/P1/visuals/peer2/visual.json"
    item = json.loads(path.read_text(encoding="utf-8"))
    item["position"]["x"] = 664
    path.write_text(json.dumps(item), encoding="utf-8")
    after = coordinator._static_visual_qa(str(report))["story"]
    assert after["source_sha256"] != before
    assert not any(x["rule"] == "spacing.peer_gutters" for x in after["top_three"])


def test_no_safe_plan_keeps_baseline_qa_without_reviewer_or_recapture(scene, tmp_path, monkeypatch):  # noqa: F811
    from vqs.powerbi.author import preflight
    from vqs.repair import spacing_repair

    monkeypatch.setattr(preflight, "check", lambda *_a, **_kw: {
        "status": "pass", "assurance": "microsoft_structural_only",
        "validation_provider": "microsoft",
    })
    monkeypatch.setattr(spacing_repair, "build_spacing_plan", lambda *_a, **_kw: {})
    from vqs import pipeline

    original = pipeline.propose_candidates

    def no_safe(*args, **kwargs):
        result = original(*args, **kwargs)
        return {**result, "plan": None, "candidates": []}

    monkeypatch.setattr(pipeline, "propose_candidates", no_safe)

    class NeverReview:
        reviewer_id = "fictional-reviewer"
        calls = 0

        def review(self, _bundle):
            self.calls += 1
            raise AssertionError("an early blocked repair must not spend reviewer calls")

    reviewer = NeverReview()
    root = tmp_path / "runs"
    result = coordinator.run_workflow(
        report_dir=str(scene), mode="repair", scope="desktop",
        config={"data_permissions": {"allow_desktop": True}},
        run_root=str(root), run_id="no-safe-plan", reviewer=reviewer,
    )
    assert result["verdict"] == "blocked"
    stages = {s["stage"]: s for s in result["stages"]}
    assert stages["baseline_capture"]["status"] == "pass"
    assert stages["repair"]["status"] == "blocked"
    assert "recapture" not in stages
    assert stages["handoff"]["status"] == "blocked"
    assert result["summary"]["visual_qa"]["runtime"]["bundle_evidence_mode"] == "current_runtime_fresh"
    assert (root / "no-safe-plan" / "visual-qa.json").is_file()
    assert reviewer.calls == 0
