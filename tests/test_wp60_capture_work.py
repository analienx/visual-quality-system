"""WP-60 exact capture request accounting and lazy-model warmup negative controls."""
from __future__ import annotations

import json

import pytest

from tests.test_capture_gates import FakePort, _make_report, _ready
from tests.test_capture_plan import _make_pbip, _run_fake_capture
from tests.test_model_warmup import _with_priming
from vqs import capture as capture_mod
from vqs.powerbi.modeling import ModelingError
from vqs.review.bundle import pack


def _work(root):
    return json.loads((root / "capture-work.json").read_text(encoding="utf-8"))


def test_ready_owned_candidate_needs_no_warmup(tmp_path, monkeypatch):
    report = _make_report(tmp_path)
    events = []
    _with_priming(monkeypatch, report, events)
    port = FakePort([_ready(), _ready()])
    monkeypatch.setattr(capture_mod, "_resolve_modeling", lambda *_a, **_kw: (port, True))
    root = tmp_path / "renders"
    manifest = capture_mod.capture(str(report), str(root), wait_seconds=1, owned_candidate=True)
    assert events == ["authoritative"]
    assert "model_warmup" not in manifest
    work = _work(root)
    assert work["warmup_requests"] == 0
    assert work["bridge_screenshot_requests"] == work["requested_page_attempts"] == 1
    assert work["fresh_verified_pages"] == 1
    assert work["status"] == "manifest_written"


def test_invalid_readiness_never_warms_or_captures(tmp_path, monkeypatch):
    report = _make_report(tmp_path)
    events = []
    _with_priming(monkeypatch, report, events)
    port = FakePort([_ready(populated=False)])
    monkeypatch.setattr(capture_mod, "_resolve_modeling", lambda *_a, **_kw: (port, True))
    root = tmp_path / "renders"
    with pytest.raises(OSError, match="Data not populated"):
        capture_mod.capture(str(report), str(root), wait_seconds=1, owned_candidate=True)
    assert events == []
    work = _work(root)
    assert work["bridge_screenshot_requests"] == 0
    assert work["status"] == "unsealed"


def test_unrelated_modeling_error_does_not_trigger_warmup(tmp_path, monkeypatch):
    report = _make_report(tmp_path)
    events = []
    _with_priming(monkeypatch, report, events)
    port = FakePort([_ready()])

    def refusal(_scope):
        raise ModelingError("local MCP instance has unsafe connection host")

    port.readiness = refusal
    monkeypatch.setattr(capture_mod, "_resolve_modeling", lambda *_a, **_kw: (port, True))
    root = tmp_path / "renders"
    with pytest.raises(ModelingError, match="unsafe connection host"):
        capture_mod.capture(str(report), str(root), wait_seconds=1, owned_candidate=True)
    assert not events
    assert _work(root)["bridge_screenshot_requests"] == 0


def test_full_incremental_and_zero_capture_reuse_count_actual_requests(tmp_path, monkeypatch):
    report = _make_pbip(tmp_path)
    first, second, third = (tmp_path / f"render{i}" for i in range(3))
    _run_fake_capture(monkeypatch, report, first)
    work = _work(first)
    assert work["bridge_screenshot_requests"] == 1
    assert work["requested_page_attempts"] == work["fresh_verified_pages"] == 3
    assert work["carried_verified_pages"] == 0
    bundle = tmp_path / "bundle"
    pack(str(report), str(first), str(bundle), fixer_id="fixer")
    visual = report / "definition/pages/p2/visuals/v2/visual.json"
    item = json.loads(visual.read_text(encoding="utf-8"))
    item["position"]["x"] = 32
    visual.write_text(json.dumps(item), encoding="utf-8")
    calls = []
    _run_fake_capture(monkeypatch, report, second, baseline_bundle=str(bundle), calls=calls)
    work = _work(second)
    assert work["bridge_screenshot_requests"] == len([c for c in calls if c[0] == "screenshot"]) == 1
    assert work["requested_page_attempts"] == work["fresh_verified_pages"] == 1
    assert work["carried_verified_pages"] == 2
    attempts = json.loads((second / "capture-attempts.json").read_text(encoding="utf-8"))
    assert attempts["pages"]["p2"]["attempts"] == 1
    assert attempts["pages"]["p2"]["method"] == "screenshot"
    # Same-source zero capture uses a fresh full baseline for this revision;
    # carried lineage never becomes an implicit trust shortcut.
    full = tmp_path / "full-new"
    _run_fake_capture(monkeypatch, report, full)
    fresh_bundle = tmp_path / "fresh-bundle"
    pack(str(report), str(full), str(fresh_bundle), fixer_id="fixer")
    _run_fake_capture(monkeypatch, report, third, baseline_bundle=str(fresh_bundle))
    work = _work(third)
    assert work["bridge_screenshot_requests"] == work["requested_page_attempts"] == 0
    assert work["fresh_verified_pages"] == 0
    assert work["carried_verified_pages"] == 3
