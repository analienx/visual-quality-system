"""Tests for WP-51 capture planning, incremental verified capture, lineage, and review cache."""
from __future__ import annotations

import json
import struct
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vqs import capture as capture_mod
from vqs.capture_plan import (
    FINGERPRINT_SCHEMA,
    SNAPSHOT_ATTESTATION_SCHEMA,
    compute_page_fingerprints,
    plan_capture,
    validate_page_provenance,
)
from vqs.capture_plan import SCHEMA as PLAN_SCHEMA
from vqs.pbir import source_digest
from vqs.review.bundle import pack as pack_bundle
from vqs.review.bundle import verify as verify_bundle
from vqs.review.cache import ReviewDeduplicationCache, review_cache_key

_SNAP_A = "a" * 64
_SNAP_B = "b" * 64


def _make_attestation(
    source_sha256: str,
    *,
    snapshot_sha256: str = _SNAP_A,
    desktop_pid: int = 4242,
    model: str = "Sample.SemanticModel",
    method: str = "tabular-metadata-and-table-checksums-v1",
    observed_utc: str | None = None,
) -> dict:
    return {
        "schema": SNAPSHOT_ATTESTATION_SCHEMA,
        "snapshot_sha256": snapshot_sha256,
        "method": method,
        "model": model,
        "desktop_pid": desktop_pid,
        "source_sha256": source_sha256,
        "observed_utc": observed_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "attested_by": "modeling_port",
    }


def _png_bytes(width: int, height: int, *, seed: int = 0) -> bytes:
    """Non-uniform 8-bit RGB PNG built with Python stdlib only."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    rows = []
    for y in range(height):
        c1 = bytes([(240 + seed) % 256, 240, 240]) * (width // 2)
        c2 = bytes([30, (80 + (y % 40) + seed) % 256, 160]) * (width - width // 2)
        rows.append(b"\x00" + c1 + c2)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"".join(rows), 1)) + chunk(b"IEND", b"")


def _make_pbip(tmp_path: Path, *, pages: tuple[str, ...] = ("p1", "p2", "p3")) -> Path:
    root = tmp_path / "Sample"
    report = root / "Sample.Report"
    model = root / "Sample.SemanticModel"
    (root / "Sample.pbip").parent.mkdir(parents=True, exist_ok=True)
    (root / "Sample.pbip").write_text(json.dumps({
        "version": "1.0",
        "artifacts": [{"report": {"path": "Sample.Report"}}],
    }), encoding="utf-8")
    (report / "definition").mkdir(parents=True, exist_ok=True)
    (report / "definition.pbir").write_text(json.dumps({
        "version": "4.0",
        "datasetReference": {"byPath": {"path": "../Sample.SemanticModel"}},
    }), encoding="utf-8")
    (report / "definition" / "version.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0",
    }), encoding="utf-8")
    (report / "definition" / "report.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json",
        "themeCollection": {"baseTheme": {"name": "CY24SU10", "type": "SharedResources"}},
    }), encoding="utf-8")
    theme_path = report / "StaticResources" / "RegisteredResources" / "Theme.json"
    theme_path.parent.mkdir(parents=True, exist_ok=True)
    theme_path.write_text(json.dumps({"name": "Corp", "dataColors": ["#118DFF", "#12239E"]}), encoding="utf-8")

    pages_dir = report / "definition" / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    (pages_dir / "pages.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": list(pages),
    }), encoding="utf-8")
    for idx, pid in enumerate(pages, start=1):
        pdir = pages_dir / pid
        vdir = pdir / "visuals" / f"v{idx}"
        vdir.mkdir(parents=True, exist_ok=True)
        (pdir / "page.json").write_text(json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.0.0/schema.json",
            "name": pid,
            "displayName": f"Page {idx}",
            "width": 640,
            "height": 480,
        }), encoding="utf-8")
        (vdir / "visual.json").write_text(json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
            "name": f"v{idx}",
            "position": {"x": 20, "y": 20, "width": 200, "height": 120, "z": 1},
            "visual": {"visualType": "card", "objects": {}, "visualContainerObjects": {}},
        }), encoding="utf-8")
    (model / "definition" / "tables").mkdir(parents=True, exist_ok=True)
    (model / "definition.pbism").write_text(json.dumps({"version": "4.2"}), encoding="utf-8")
    (model / "definition" / "model.tmdl").write_text("model Model\n\tculture: en-US\n", encoding="utf-8")
    (model / "definition" / "tables" / "Sales.tmdl").write_text(
        "table Sales\n\tmeasure Revenue = SUM(Sales[Amount])\n\t\tformatString: \"$#,0\"\n",
        encoding="utf-8",
    )
    return report


class _FakeModeling:
    def __init__(
        self,
        *,
        rowcount: int = 120,
        query_hash: str = "1" * 64,
        attested_snapshot: str | None = _SNAP_A,
        desktop_pid: int = 4242,
    ) -> None:
        self.rowcount = rowcount
        self.query_hash = query_hash
        self.attested_snapshot = attested_snapshot
        self.desktop_pid = desktop_pid

    def readiness(self, scope) -> dict:
        doc = {
            "populated": True,
            "method": "modeling-mcp:repeat-query",
            "probe_table": "Sales",
            "query_hash": self.query_hash,
            "rowcount": self.rowcount,
            "data_rows": self.rowcount,
            "scope_echo": {
                "model": "Sample.SemanticModel",
                "source_sha256": scope.source_sha256,
                "roles": list(scope.roles),
                "filters": scope.filters,
                "period": scope.period,
            },
        }
        if self.attested_snapshot is not None:
            doc["data_snapshot_attestation"] = _make_attestation(
                scope.source_sha256,
                snapshot_sha256=self.attested_snapshot,
                desktop_pid=self.desktop_pid,
            )
        return doc


def _run_fake_capture(
    monkeypatch: pytest.MonkeyPatch,
    report: Path,
    renders_dir: Path,
    *,
    baseline_bundle: str | None = None,
    calls: list[list[str]] | None = None,
    seed: int = 0,
    viewport: str = "640x480@1x",
    scale: int = 1,
    rowcount: int = 120,
    query_hash: str = "1" * 64,
    data_snapshot_sha256: str | None = _SNAP_A,
    attested_snapshot: str | None = _SNAP_A,
    pass_viewport: bool = True,
) -> dict:
    recorded = calls if calls is not None else []
    status_payload = {
        "instances": [{
            "pid": 4242,
            "reportDir": str(report),
            "currentFilePath": str(report.with_suffix(".pbip")),
            "bridgeStatus": "connected",
            "hasUnsavedChanges": False,
            "desktopVersion": "2.159.883.0",
            **({"viewport": viewport} if pass_viewport else {}),
        }],
    }

    def fake_bridge(args: list[str], timeout: int) -> tuple[int, str]:
        recorded.append(list(args))
        if args[0] == "--version":
            return 0, "1.0.0"
        if args[0] == "status":
            return 0, json.dumps(status_payload)
        if args[0] == "screenshot-all":
            out_dir = Path(args[args.index("--output-dir") + 1])
            shots = []
            for idx, pid in enumerate(("p1", "p2", "p3")):
                target = out_dir / f"{pid}.png"
                target.write_bytes(_png_bytes(640, 480, seed=seed + idx))
                shots.append({"pageId": pid, "outputPath": str(target), "viewport": viewport})
            return 0, json.dumps({"status": "ok", "screenshots": shots, "failures": []})
        if args[0] == "screenshot":
            pid = args[1]
            target = Path(args[args.index("--output") + 1])
            target.write_bytes(_png_bytes(640, 480, seed=seed + 50))
            return 0, json.dumps({"status": "ok", "pageId": pid, "outputPath": str(target), "viewport": viewport})
        raise AssertionError(f"unexpected bridge args: {args}")

    monkeypatch.setattr(capture_mod, "_bridge", fake_bridge)
    effective_attested = (
        attested_snapshot
        if attested_snapshot is not _SNAP_A or data_snapshot_sha256 is not None
        else None
    )
    if attested_snapshot == _SNAP_A and data_snapshot_sha256 not in (None, _SNAP_A):
        effective_attested = data_snapshot_sha256
    return capture_mod.capture(
        str(report),
        str(renders_dir),
        pid=4242,
        scale=scale,
        modeling=_FakeModeling(
            rowcount=rowcount,
            query_hash=query_hash,
            attested_snapshot=effective_attested,
        ),
        baseline_bundle=baseline_bundle,
        data_snapshot_sha256=data_snapshot_sha256,
        viewport=viewport if pass_viewport else None,
    )


def _base_readiness() -> dict:
    return {
        "populated": True,
        "method": "modeling-mcp:repeat-query",
        "probe_table": "Sales",
        "query_hash": "1" * 64,
        "rowcount": 120,
        "data_rows": 120,
        "scope_echo": {
            "model": "Sample.SemanticModel",
            "roles": [],
            "filters": None,
            "period": None,
        },
    }


def test_single_page_edit_reuses_unchanged_pages_with_verified_data_snapshot(tmp_path, monkeypatch):
    report = _make_pbip(tmp_path)
    calls1: list[list[str]] = []
    renders1 = tmp_path / "renders1"
    manifest1 = _run_fake_capture(monkeypatch, report, renders1, calls=calls1)
    assert manifest1["capture_strategy"] == "full_capture"
    assert any(cmd[0] == "screenshot-all" for cmd in calls1)

    bundle1 = tmp_path / "bundle1"
    pack_bundle(str(report), str(renders1), str(bundle1), fixer_id="fixer-a")
    verify_bundle(str(bundle1), report=str(report))

    # Modify ONLY one visual on p2.
    v2_path = report / "definition" / "pages" / "p2" / "visuals" / "v2" / "visual.json"
    v2_doc = json.loads(v2_path.read_text(encoding="utf-8"))
    v2_doc["position"]["x"] = 32
    v2_path.write_text(json.dumps(v2_doc), encoding="utf-8")

    plan = plan_capture(
        report,
        baseline_bundle=bundle1,
        scale=1,
        readiness=_base_readiness(),
        data_snapshot_attestation=_make_attestation(source_digest(report), snapshot_sha256=_SNAP_A),
        desktop_version="2.159.883.0",
        bridge_version=[1, 0, 0],
        viewport="640x480@1x",
        _trusted_live_modeling=True,
    )
    assert plan["schema"] == PLAN_SCHEMA
    assert plan["strategy"] == "incremental_partial_capture"
    assert plan["pages_to_capture"] == ["p2"]
    assert plan["pages_reusable"] == ["p1", "p3"]
    assert plan["decisions"]["p2"]["reason"] == "page_source_changed"

    # Incremental live capture skips screenshot-all and only captures p2.
    calls2: list[list[str]] = []
    renders2 = tmp_path / "renders2"
    manifest2 = _run_fake_capture(
        monkeypatch, report, renders2, baseline_bundle=str(bundle1), calls=calls2, seed=10,
    )
    assert manifest2["capture_strategy"] == "incremental_partial_capture"
    assert not any(cmd[0] == "screenshot-all" for cmd in calls2)
    screenshot_cmds = [cmd for cmd in calls2 if cmd[0] == "screenshot"]
    assert len(screenshot_cmds) == 1 and screenshot_cmds[0][1] == "p2"
    assert manifest2["page_provenance"]["p1"]["origin"] == "carried_verified"
    assert manifest2["page_provenance"]["p3"]["origin"] == "carried_verified"
    assert manifest2["page_provenance"]["p2"]["origin"] == "fresh_capture"

    bundle2 = tmp_path / "bundle2"
    pack_bundle(str(report), str(renders2), str(bundle2), fixer_id="fixer-a")
    verified = verify_bundle(str(bundle2), report=str(report))
    assert verified["status"] == "valid"


def test_f02_countrows_alone_or_changed_data_snapshot_never_reuses_stale_screenshots(tmp_path, monkeypatch):
    """F02 negative control: matching COUNTROWS without data_snapshot_sha256, OR changed
    data_snapshot_sha256 with identical rowcount=120, MUST force full fresh capture.
    """
    report = _make_pbip(tmp_path)
    # 1. Baseline captured WITHOUT data_snapshot_sha256 (only COUNTROWS readiness).
    renders_unproven = tmp_path / "renders_unproven"
    _run_fake_capture(monkeypatch, report, renders_unproven, data_snapshot_sha256=None)
    bundle_unproven = tmp_path / "bundle_unproven"
    pack_bundle(str(report), str(renders_unproven), str(bundle_unproven), fixer_id="fixer-a")

    calls_retry: list[list[str]] = []
    renders_retry = tmp_path / "renders_retry"
    manifest_retry = _run_fake_capture(
        monkeypatch, report, renders_retry,
        baseline_bundle=str(bundle_unproven), calls=calls_retry,
        data_snapshot_sha256=None, seed=99,
    )
    assert manifest_retry["capture_strategy"] == "full_capture"
    assert any(cmd[0] == "screenshot-all" for cmd in calls_retry)
    assert all(p["origin"] == "fresh_capture" for p in manifest_retry["page_provenance"].values())

    # 2. Baseline WITH data_snapshot_sha256=_SNAP_A, then data values change (_SNAP_B) with SAME rowcount=120!
    renders_a = tmp_path / "renders_a"
    _run_fake_capture(monkeypatch, report, renders_a, data_snapshot_sha256=_SNAP_A)
    bundle_a = tmp_path / "bundle_a"
    pack_bundle(str(report), str(renders_a), str(bundle_a), fixer_id="fixer-a")

    calls_b: list[list[str]] = []
    renders_b = tmp_path / "renders_b"
    manifest_b = _run_fake_capture(
        monkeypatch, report, renders_b,
        baseline_bundle=str(bundle_a), calls=calls_b,
        rowcount=120, query_hash="1" * 64, data_snapshot_sha256=_SNAP_B, seed=77,
    )
    assert manifest_b["capture_strategy"] == "full_capture"
    assert any(cmd[0] == "screenshot-all" for cmd in calls_b)
    assert all(p["origin"] == "fresh_capture" for p in manifest_b["page_provenance"].values())


def test_f11_viewport_theme_runtime_and_tampered_baseline_invalidate_all_pages(tmp_path, monkeypatch):
    report = _make_pbip(tmp_path)
    renders1 = tmp_path / "renders1"
    _run_fake_capture(monkeypatch, report, renders1)
    bundle1 = tmp_path / "bundle1"
    pack_bundle(str(report), str(renders1), str(bundle1), fixer_id="fixer-a")

    # F11: runtime viewport mismatch invalidates ALL pages!
    plan_vp = plan_capture(
        report,
        baseline_bundle=bundle1,
        scale=1,
        readiness=_base_readiness(),
        data_snapshot_attestation=_make_attestation(source_digest(report), snapshot_sha256=_SNAP_A),
        desktop_version="2.159.883.0",
        bridge_version=[1, 0, 0],
        viewport="1280x960@2x",
        _trusted_live_modeling=True,
    )
    assert plan_vp["strategy"] == "full_capture"
    assert all(d["reason"] == "runtime_viewport_changed" for d in plan_vp["decisions"].values())

    # Runtime state changes invalidate ALL pages.
    for kwargs in (
        {"scale": 2},
        {"desktop_version": "2.160.0.0"},
        {"bridge_version": [1, 1, 0]},
        {"interactions": ["slicer:Region=West"]},
        {"readiness": {**_base_readiness(), "rowcount": 500}},
    ):
        plan = plan_capture(
            report,
            baseline_bundle=bundle1,
            scale=kwargs.get("scale", 1),
            readiness=kwargs.get("readiness", _base_readiness()),
            data_snapshot_attestation=_make_attestation(source_digest(report), snapshot_sha256=_SNAP_A),
            desktop_version=kwargs.get("desktop_version", "2.159.883.0"),
            bridge_version=kwargs.get("bridge_version", [1, 0, 0]),
            interactions=kwargs.get("interactions"),
            viewport="640x480@1x",
            _trusted_live_modeling=True,
        )
        assert plan["strategy"] == "full_capture"
        assert plan["reused_count"] == 0

    # Theme change invalidates ALL pages.
    theme = report / "StaticResources" / "RegisteredResources" / "Theme.json"
    theme.write_text(json.dumps({"name": "Corp", "dataColors": ["#FF0000"]}), encoding="utf-8")
    plan_theme = plan_capture(
        report, baseline_bundle=bundle1, scale=1, readiness=_base_readiness(),
        data_snapshot_attestation=_make_attestation(source_digest(report), snapshot_sha256=_SNAP_A),
        desktop_version="2.159.883.0",
        bridge_version=[1, 0, 0], viewport="640x480@1x",
        _trusted_live_modeling=True,
    )
    assert plan_theme["strategy"] == "full_capture"
    assert all(d["reason"] == "global_source_changed" for d in plan_theme["decisions"].values())

    # Tampered baseline PNG fails baseline verification closed.
    (bundle1 / "p1.png").write_bytes(b"corrupted")
    plan_tampered = plan_capture(
        report, baseline_bundle=bundle1, scale=1, readiness=_base_readiness(),
        data_snapshot_attestation=_make_attestation(source_digest(report), snapshot_sha256=_SNAP_A),
        desktop_version="2.159.883.0",
        bridge_version=[1, 0, 0], viewport="640x480@1x",
        _trusted_live_modeling=True,
    )
    assert plan_tampered["strategy"] == "full_capture"
    assert plan_tampered["baseline_error"] == "baseline_unverified"


def test_reuse_all_verified_skips_all_screenshots_when_source_and_data_snapshot_match(tmp_path, monkeypatch):
    report = _make_pbip(tmp_path)
    renders1 = tmp_path / "renders1"
    _run_fake_capture(monkeypatch, report, renders1)
    bundle1 = tmp_path / "bundle1"
    pack_bundle(str(report), str(renders1), str(bundle1), fixer_id="fixer-a")

    calls2: list[list[str]] = []
    renders2 = tmp_path / "renders2"
    manifest2 = _run_fake_capture(
        monkeypatch, report, renders2, baseline_bundle=str(bundle1), calls=calls2,
    )
    assert manifest2["capture_strategy"] == "reuse_all_verified"
    assert not any(cmd[0] in ("screenshot", "screenshot-all") for cmd in calls2)
    assert all(p["origin"] == "carried_verified" for p in manifest2["page_provenance"].values())


def test_f10_provenance_lineage_rejects_self_reference_and_fingerprint_contradictions():
    fp = "c" * 64
    bundle_id = "d" * 64
    valid_fps = {
        "schema": FINGERPRINT_SCHEMA,
        "source_sha256": "e" * 64,
        "global_fingerprint": "1" * 64,
        "global_source_sha256": "2" * 64,
        "runtime_context_sha256": "3" * 64,
        "data_snapshot_sha256": _SNAP_A,
        "pages": {"p1": fp},
    }
    # 1. Self-referential carried bundle digest rejected.
    self_ref = {
        "p1": {
            "origin": "carried_verified",
            "page_fingerprint": fp,
            "carried_from_page_fingerprint": fp,
            "carried_from_bundle_sha256": bundle_id,
            "original_source_sha256": "e" * 64,
            "data_snapshot_sha256": _SNAP_A,
            "sha256": "f" * 64,
        },
    }
    probs = validate_page_provenance(
        self_ref,
        expected_pages=["p1"],
        page_images={"p1": "p1.png"},
        files={"p1.png": "f" * 64},
        page_fingerprints=valid_fps,
        manifest_source_sha256="e" * 64,
        bundle_sha256=bundle_id,
    )
    assert any("self-referential" in p for p in probs)

    # 2. Fingerprint mismatch against page_fingerprints rejected.
    wrong_fp = dict(self_ref["p1"], carried_from_bundle_sha256="9" * 64, page_fingerprint="0" * 64)
    probs2 = validate_page_provenance(
        {"p1": wrong_fp},
        expected_pages=["p1"],
        page_images={"p1": "p1.png"},
        files={"p1.png": "f" * 64},
        page_fingerprints=valid_fps,
        manifest_source_sha256="e" * 64,
        bundle_sha256=bundle_id,
    )
    assert any("contradicts page_fingerprints" in p for p in probs2)


def test_compute_fingerprints_rejects_invalid_inputs(tmp_path):
    report = _make_pbip(tmp_path)
    with pytest.raises(ValueError):
        compute_page_fingerprints(report, scale=3)
    with pytest.raises(ValueError, match="data_snapshot_sha256"):
        compute_page_fingerprints(report, data_snapshot_sha256="not-hex")
    with pytest.raises(TypeError):
        compute_page_fingerprints(report, interactions="not-a-list")  # type: ignore[arg-type]


def test_review_deduplication_cache_hits_misses_and_tamper_rejection(tmp_path):
    cache_file = tmp_path / "review-cache.json"
    cache = ReviewDeduplicationCache(cache_file)
    k1 = review_cache_key(
        image_sha256="a" * 64,
        crop_sha256="b" * 64,
        specialist="kpi_clipping",
        prompt_version="kpi-clipping/v2-target-only",
        prompt_sha256="c" * 64,
        model_id="model-a",
        effort="high",
    )
    k2 = review_cache_key(
        image_sha256="a" * 64,
        crop_sha256="b" * 64,
        specialist="kpi_clipping",
        prompt_version="kpi-clipping/v2-target-only",
        prompt_sha256="d" * 64,  # prompt content changed!
        model_id="model-a",
        effort="high",
    )
    assert k1 != k2
    assert cache.get(k1, expected_model="model-a") is None
    cache.put(k1, {"verdict": "pass", "receipt": {"actual_model": "model-a"}})
    reloaded = ReviewDeduplicationCache(cache_file)
    hit = reloaded.get(k1, expected_model="model-a")
    assert hit is not None and hit["payload"]["verdict"] == "pass"
    # Wrong expected model must MISS even on same key!
    assert reloaded.get(k1, expected_model="model-b") is None
    assert reloaded.get(k2, expected_model="model-a") is None

    # Tampering persisted payload must fail closed.
    raw = json.loads(cache_file.read_text(encoding="utf-8"))
    raw["entries"][k1]["payload"]["verdict"] = "fail"
    cache_file.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        ReviewDeduplicationCache(cache_file)
