"""Author review controls for repair atomicity, live evidence and source regression."""
from __future__ import annotations

import json
import shutil

import pytest

from tests.test_capture_gates import FakePort, _make_report, _ready, _stub
from tests.test_premium_preflight import _report, _write_cards
from tests.test_wp60_coordinator import _op, _plan
from vqs import capture, coordinator
from vqs.pbir import source_digest
from vqs.repair import spacing_repair


def test_conflicting_batch_holds_existing_matching_fragment_too():
    a, b = _op("P1", "a", "x", 10, 20), _op("P1", "b", "x", 100, 110)
    conflict = _op("P1", "c", "y", 10, 30)
    c = _op("P2", "c", "x", 10, 20)
    merged, retained, held = coordinator._merge_spacing_batch(_plan(a, conflict), _plan(a, b, c))
    assert merged["operations"] == [c]
    assert retained == [c]
    assert {h["selector"]["visual"] for h in held} == {"a", "b", "c"}


def test_partition_extra_geometry_invalidates_entire_page_batch():
    a, b = _op("P1", "a", "x", 10, 20), _op("P1", "b", "x", 100, 110)
    extra = _op("P1", "c", "y", 10, 30)
    merged, retained, held = coordinator._preserve_spacing_batches(_plan(a, b, extra), [a, b])
    assert merged is None and not retained
    assert len(held) == 3


def test_duplicate_geometry_invalidates_batch():
    a, b = _op("P1", "a", "x", 10, 20), _op("P1", "b", "x", 100, 110)
    merged, retained, held = coordinator._preserve_spacing_batches(_plan(a, a, b), [a, b])
    assert merged is None and not retained and held


def test_mutable_table_counts_and_unchanged_primary_probe_do_not_hide_drift(tmp_path, monkeypatch):
    report = _make_report(tmp_path)
    _stub(monkeypatch, report, actions={"p1": "ok"})
    counts = {"Sales": 42, "Other": 20}

    class MutablePort(FakePort):
        def readiness(self, scope):
            if self.calls:
                counts["Other"] = 21
            result = super().readiness(scope)
            result["table_counts"] = counts
            return result

    port = MutablePort([_ready(), _ready()])
    with pytest.raises(OSError, match="Data changed during capture"):
        capture.capture(str(report), str(tmp_path / "renders"), modeling=port, wait_seconds=1)
    assert not (tmp_path / "renders" / "capture-manifest.json").exists()


@pytest.mark.parametrize("bad", [{"Sales": True}, {"Sales": -1}, ["Sales"], {"Sales": float("nan")}])
def test_bad_optional_counts_block_before_capture(tmp_path, monkeypatch, bad):
    report = _make_report(tmp_path)
    _stub(monkeypatch, report, actions={"p1": "ok"})
    port = FakePort([_ready(table_counts=bad)])
    with pytest.raises(OSError, match="table_counts"):
        capture.capture(str(report), str(tmp_path / "renders"), modeling=port, wait_seconds=1)
    assert not (tmp_path / "renders" / "capture-manifest.json").exists()


def _pair(tmp_path, *, off_grid=False):
    before = _report(tmp_path)
    _write_cards(before, off_grid=off_grid)
    after = tmp_path / "candidate.Report"
    shutil.copytree(before, after)
    return before, after


def _move(report, x):
    path = report / "definition/pages/P1/visuals/peer2/visual.json"
    item = json.loads(path.read_text(encoding="utf-8"))
    item["position"]["x"] = x
    path.write_text(json.dumps(item), encoding="utf-8")


def _compare(before, after):
    return spacing_repair.compare_candidate_layout(
        before, after, baseline_sha256=source_digest(before),
        candidate_sha256=source_digest(after), touched_pages={"P1"})


def test_candidate_layout_blocks_new_overlap_and_gutter_regression(tmp_path):
    before, after = _pair(tmp_path)
    _move(after, 600)
    result = _compare(before, after)
    assert result["status"] == "fail"
    assert result["regressions"]
    assert result["baseline_source_sha256"] == source_digest(before)


def test_candidate_layout_accepts_proven_improvement_not_render_acceptance(tmp_path):
    before, after = _pair(tmp_path, off_grid=True)
    _move(after, 664)
    result = _compare(before, after)
    assert result["status"] == "pass"
    assert not result["regressions"]
    assert result["authority"] == "source geometry only; no rendered or data acceptance"


def test_candidate_layout_rejects_stale_binding(tmp_path):
    before, after = _pair(tmp_path)
    result = spacing_repair.compare_candidate_layout(
        before, after, baseline_sha256="0" * 64,
        candidate_sha256=source_digest(after), touched_pages={"P1"})
    assert result["status"] == "blocked"


def test_candidate_layout_detects_worsening_existing_overlap(tmp_path):
    before, after = _pair(tmp_path)
    _move(before, 625)
    _move(after, 600)
    assert _compare(before, after)["status"] == "fail"


@pytest.mark.parametrize("extra,reason", [
    ({"table_counts": {"Sales": 41}}, "primary probe"),
    ({"table_counts": {"Sales": 42, "Aux": 0}}, "empty table_counts"),
    ({"table_counts": {"Sales": 42}, "probed_tables": ["Sales", "Other"]}, "probed_tables"),
    ({"auxiliary_empty_tables": "Sales"}, "auxiliary_empty_tables"),
    ({"coverage": {"full": True}}, "coverage"),
])
def test_contradictory_optional_readiness_is_refused(tmp_path, monkeypatch, extra, reason):
    report = _make_report(tmp_path)
    _stub(monkeypatch, report, actions={"p1": "ok"})
    with pytest.raises(OSError, match=reason):
        capture.capture(str(report), str(tmp_path / "renders"), wait_seconds=1,
                        modeling=FakePort([_ready(**extra)]))


def test_incomplete_visual_inventory_is_not_a_clean_comparison(tmp_path):
    before, after = _pair(tmp_path)
    for report in (before, after):
        path = report / "definition/pages/P1/visuals/peer2/visual.json"
        path.write_text("[]", encoding="utf-8")
    result = _compare(before, after)
    assert result["status"] == "blocked"


def test_identical_layout_is_not_a_regression(tmp_path):
    before, after = _pair(tmp_path, off_grid=True)
    assert _compare(before, after)["status"] == "pass"


def test_valid_auxiliary_empty_table_remains_supported(tmp_path, monkeypatch):
    report = _make_report(tmp_path)
    _stub(monkeypatch, report, actions={"p1": "ok"})
    ready = _ready(table_counts={"Sales": 42, "Aux": None},
                   probed_tables=["Aux", "Sales"], auxiliary_empty_tables=["Aux"])
    manifest = capture.capture(str(report), str(tmp_path / "renders"), wait_seconds=1,
                               modeling=FakePort([ready, ready]))
    assert manifest["data_readiness"]["table_counts"] == {"Sales": 42, "Aux": None}
