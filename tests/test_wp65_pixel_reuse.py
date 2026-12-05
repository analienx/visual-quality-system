"""Exact-input measurement reuse must never reuse evidence authority."""
from __future__ import annotations

import hashlib
import json
import shutil
from collections import OrderedDict

import pytest

from tests.test_visual_regions import _scene_bundle
from vqs.pbir import source_digest
from vqs.review.bundle import pack
from vqs.visual import pixel_quality as pixel
from vqs.visual.regions import RegionError, build_regions


def _scene(root, **kw):
    root.mkdir()
    report, bundle = _scene_bundle(root, **kw)
    regions = root / "regions"
    built = build_regions(str(bundle), str(regions), report=str(report))
    return report, bundle, regions, built


def _audit(scene, **kw):
    return pixel.audit_regions(str(scene[1]), str(scene[2]), report=str(scene[0]), **kw)


def _track(monkeypatch):
    original = pixel.inspect_pixels
    calls = []

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(pixel, "inspect_pixels", spy)
    return calls


def _revision(scene, target):
    # Repack the exact same pixels against a real changed source.
    report, _, _, _ = scene
    source = report / "definition/pages/p1/visuals/v1/visual.json"
    doc = json.loads(source.read_text(encoding="utf-8"))
    doc["position"]["z"] += 1
    source.write_text(json.dumps(doc), encoding="utf-8")
    renders = report.parent / "renders"
    manifest_path = renders / "capture-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["source_sha256"] = source_digest(report)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    bundle = target / "bundle"
    pack(str(report), str(renders), str(bundle), "fixture-owner")
    regions = target / "regions"
    built = build_regions(str(bundle), str(regions), report=str(report))
    return report, bundle, regions, built


def test_repeated_exact_measurement_does_not_repeat_inspection(tmp_path, monkeypatch):
    scene = _scene(tmp_path / "a")
    calls = _track(monkeypatch)
    first = _audit(scene)
    second = _audit(scene)
    assert len(calls) == 1
    assert first == second


def test_cross_revision_rebinds_current_source_without_remeasurement(tmp_path, monkeypatch):
    scene = _scene(tmp_path / "a")
    calls = _track(monkeypatch)
    first = _audit(scene)
    target = tmp_path / "b"
    target.mkdir()
    revised = _revision(scene, target)
    second = _audit(revised)
    assert first["source_sha256"] != second["source_sha256"]
    assert second["source_sha256"] == source_digest(revised[0])
    assert second["bundle_sha256"] == revised[3]["bundle_sha256"]
    assert first["regions"] == second["regions"]
    assert len(calls) == 1


def test_policy_is_part_of_measurement_identity(tmp_path, monkeypatch):
    scene = _scene(tmp_path / "a")
    calls = _track(monkeypatch)
    built = scene[3]
    _audit(scene)
    policy = {"schema": pixel.POLICY_SCHEMA,
              "source_sha256": built["source_sha256"], "bundle_sha256": built["bundle_sha256"],
              "targets": [{"page_id": "p1", "visual_id": "v1",
                           "requirements": {"min_content_width": .8}}]}
    _audit(scene, policy=policy)
    _audit(scene, policy=policy)
    assert len(calls) == 2


def test_cached_metrics_cannot_be_mutated_by_caller(tmp_path, monkeypatch):
    scene = _scene(tmp_path / "a")
    calls = _track(monkeypatch)
    first = _audit(scene)
    first["regions"][0]["metrics"]["injected"] = [-1, -1]
    result = _audit(scene)
    assert "injected" not in result["regions"][0]["metrics"]
    assert len(calls) == 1


def test_warm_cache_cannot_hide_tampered_crop(tmp_path, monkeypatch):
    scene = _scene(tmp_path / "a")
    calls = _track(monkeypatch)
    _audit(scene)
    path = scene[2] / scene[3]["regions"][0]["crop_image"]
    path.write_bytes(b"tampered")
    with pytest.raises((RegionError, ValueError)):
        _audit(scene)
    assert len(calls) == 1


def test_geometry_change_forces_new_measurement(tmp_path, monkeypatch):
    first = _scene(tmp_path / "a")
    second = _scene(tmp_path / "b", position={"x": 14, "y": 20, "width": 90, "height": 60, "z": 5})
    calls = _track(monkeypatch)
    _audit(first)
    _audit(second)
    _audit(second)
    assert len(calls) == 2


def test_measurement_cache_is_bounded_and_reports_actual_work(tmp_path, monkeypatch):
    first = _scene(tmp_path / "a")
    second = _scene(tmp_path / "b", position={"x": 14, "y": 20, "width": 90, "height": 60, "z": 5})
    monkeypatch.setattr(pixel, "_measurement_cache", OrderedDict())
    monkeypatch.setattr(pixel, "_MAX_MEASUREMENT_CACHE", 1)
    calls = _track(monkeypatch)
    work = {}
    _audit(first, _measurement_work=work)
    assert work == {"fresh_measurements": 1, "reused_measurements": 0}
    _audit(first, _measurement_work=work)
    assert work == {"fresh_measurements": 0, "reused_measurements": 1}
    _audit(second, _measurement_work=work)
    assert work == {"fresh_measurements": 1, "reused_measurements": 0}
    assert len(pixel._measurement_cache) == 1
    _audit(first, _measurement_work=work)
    assert work == {"fresh_measurements": 1, "reused_measurements": 0}
    assert len(calls) == 3


def test_changed_target_offset_or_pixel_content_cannot_share_measurement(monkeypatch):
    # Unit boundary: the caller's frozen PNG is already verified. Changing
    # either offset or content with the same dimensions must miss the cache.
    import io

    from PIL import Image

    def png(color):
        data = io.BytesIO()
        Image.new("RGB", (40, 40), color).save(data, format="PNG")
        return data.getvalue()

    calls = _track(monkeypatch)
    work = {"fresh_measurements": 0, "reused_measurements": 0}

    def measure(frozen, relative, kind="card"):
        return pixel._measure_verified_crop(
            frozen, crop_sha256=hashlib.sha256(frozen).hexdigest(),
            relative=relative, visual_type=kind, requirements=None, work=work)
    a, b = png("white"), png("navy")
    measure(a, [0,0,30,30])
    measure(a, [0,0,30,30])
    measure(a, [1,0,31,30])
    measure(b, [0,0,30,30])
    measure(a, [0,0,30,30], "table")
    assert len(calls) == 4
    assert work == {"fresh_measurements": 4, "reused_measurements": 1}


def test_failed_measurement_clears_old_work_counters(tmp_path, monkeypatch):
    scene = _scene(tmp_path / "a")
    _track(monkeypatch)
    work = {}
    _audit(scene, _measurement_work=work)
    assert work
    (scene[2] / scene[3]["regions"][0]["crop_image"]).write_bytes(b"bad")
    with pytest.raises((RegionError, ValueError)):
        _audit(scene, _measurement_work=work)
    assert not work


@pytest.mark.parametrize("condition,expected", [
    ("identical", "no_visible_effect"),
    ("baseline-tamper", "unavailable"),
    ("wrong-stage-source", "unavailable"),
    ("historical-baseline", "unavailable"),
    ("mixed-plan", "not_applicable"),
    ("unverified-lineage", "unavailable"),
    ("changed-canvas", "canvas_bytes_changed"),
])
def test_render_progress_requires_complete_current_geometry_only_evidence(tmp_path, condition, expected):
    from vqs.coordinator import _geometry_render_progress
    from vqs.review.bundle import verify

    before = _scene(tmp_path / "a")
    after = _scene(tmp_path / "b", position={"x":15,"y":20,"width":80,"height":60,"z":5})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    baseline = run_dir / "baseline-bundle"
    shutil.copytree(before[1], baseline)
    ev = {"source_sha256": source_digest(before[0]),
          "renders": str(before[0].parent/"renders"),
          "capture_manifest_sha256": hashlib.sha256((baseline/"capture-manifest.json").read_bytes()).hexdigest()}
    ops = [{"type":"spacing.adjust", "selector":{"page":"p1","visual":"v1"},
            "path":["position","x"],"old":14,"value":15}]
    state = {"source_sha256":ev["source_sha256"],"run_baseline_bundle":str(baseline),
             "geometry_guard":{"status":"pass"}, "plan":{"operations":ops}}
    authority = verify(str(after[1]), report=str(after[0]))
    stages = [{"stage":"baseline_capture","status":"pass","evidence":ev}]
    if condition == "baseline-tamper":
        (baseline/"capture-manifest.json").write_text("{}", encoding="utf-8")
    elif condition == "wrong-stage-source":
        ev["source_sha256"] = "0"*64
    elif condition == "historical-baseline":
        state["run_baseline_bundle"] = str(before[1])
    elif condition == "mixed-plan":
        ops.append({"type":"label.format","path":["visual","objects"]})
    elif condition == "unverified-lineage":
        authority["lineage_status"] = "parent_bundle_unverified"
    elif condition == "changed-canvas":
        # At this helper boundary the current authority is already verified;
        # the full coordinator E2E tests supply genuine changed captures.
        authority["review_images"]["p1"]["sha256"] = "a"*64
    result = _geometry_render_progress({"report_dir":str(before[0])}, state, authority, stages, run_dir)
    assert result["status"] == expected
    assert "no data or visual acceptance" in result["authority"]
    if expected == "no_visible_effect":
        assert result["identical_pages"] == ["p1"] and not result["changed_pages"]


def test_verified_manifest_swap_before_measurement_is_refused(tmp_path, monkeypatch):
    scene = _scene(tmp_path / "a")
    calls = _track(monkeypatch)
    original_verify = pixel.verify_regions
    path = scene[2] / "regions.json"

    def swap_after_verify(*args, **kwargs):
        result = original_verify(*args, **kwargs)
        path.write_bytes(path.read_bytes() + b" ")
        return result

    monkeypatch.setattr(pixel, "verify_regions", swap_after_verify)
    with pytest.raises(RegionError, match="manifest drifted"):
        _audit(scene)
    assert not calls
