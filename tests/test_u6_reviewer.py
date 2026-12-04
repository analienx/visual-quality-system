"""P0-U6: structured reviewer adapter, never a manual form as primary UX.

The ReviewPort consumes verified source-bound bundles and returns typed
observations. Tests use explicit fakes with synthetic labels that see no
pixels; PNG bytes, hashes, packs, and seals are all genuine. Hosted CI
only (no live Desktop, no live reviewer).
"""
import hashlib
import json
import shutil
import struct
import sys
import types
import zlib
from pathlib import Path

import pytest

from vqs import coordinator as coordinator_module
from vqs.config import default_config
from vqs.coordinator import run_workflow
from vqs.pbir import report_context, source_digest
from vqs.review.bundle import pack
from vqs.review.port import (
    ReviewError,
    resolve_reviewer,
    review_bundle,
)

FIXTURES = Path(__file__).parent / "powerbi" / "fixtures"
FIXER = "fixer-u6"


def _png(width: int, height: int) -> bytes:
    """Genuine 8-bit RGB PNG, left/right halves (never blank)."""
    left = width // 2
    row = b"\x00" + b"\x10\x20\x30" * left + b"\x40\x50\x60" * (width - left)
    body = zlib.compress(row * height)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", body) + chunk(b"IEND", b""))


def _calibrated_scene_png(page: dict) -> tuple[bytes, int, int]:
    """Render a genuine Desktop dotted-frame screenshot containing clean visual content."""
    from fractions import Fraction

    canvas = page.get("canvas") or [1280, 720]
    cw, ch = int(canvas[0]), int(canvas[1])
    # Pick a uniform scale in [1/2, 3] whose pixel width is divisible by the 6px dot period
    # and whose pixel height is >= 300 so locate_desktop_canvas proves exact uniform mapping.
    scale = Fraction(1, 1)
    for cand in (Fraction(1, 1), Fraction(3, 4), Fraction(3, 2), Fraction(6, 5), Fraction(3, 1)):
        pw_f = cw * cand
        ph_f = ch * cand
        if (pw_f.denominator == 1 and ph_f.denominator == 1
                and int(pw_f) % 6 == 0 and int(ph_f) >= 300):
            scale = cand
            break
    pw, ph = int(cw * scale), int(ch * scale)
    top_y = 60
    stroke = 3
    period = 6
    bottom_y = top_y + stroke + ph
    win_w = pw + 140
    win_h = bottom_y + stroke + 60
    buf = bytearray([255, 255, 255] * (win_w * win_h))

    def fill(x0: int, y0: int, x1: int, y1: int, rgb: tuple[int, int, int]) -> None:
        r, g, b = rgb
        x0, x1 = max(0, x0), min(win_w, x1)
        y0, y1 = max(0, y0), min(win_h, y1)
        span = bytes([r, g, b]) * max(0, x1 - x0)
        for y in range(y0, y1):
            start = (y * win_w + x0) * 3
            buf[start:start + len(span)] = span

    # Right Desktop chrome pane + seam matching Desktop dotted-page-boundary detector.
    fill(pw + 1, 0, pw + 2, win_h, (209, 213, 219))
    fill(pw + 2, 0, win_w, win_h, (249, 250, 251))
    # Top and bottom dotted page boundary bars.
    for x in range(pw):
        if x % period in (2, 3, 4):
            fill(x, top_y, x + 1, top_y + stroke, (75, 85, 99))
            fill(x, bottom_y, x + 1, bottom_y + stroke, (75, 85, 99))
    # Clean, well-padded high-contrast content centered inside each visual rect.
    ink = (20, 45, 95)
    canvas_top = top_y + stroke
    for visual in page.get("visuals", []):
        pos = visual.get("position") if isinstance(visual.get("position"), dict) else visual
        vx = round(float(pos.get("x", 0)) * float(scale))
        vy = round(float(pos.get("y", 0)) * float(scale))
        vw = round(float(pos.get("width", 0)) * float(scale))
        vh = round(float(pos.get("height", 0)) * float(scale))
        if vw < 24 or vh < 24:
            continue
        mx, my = max(12, vw // 5), max(10, vh // 4)
        fill(vx + mx, canvas_top + vy + my,
             vx + vw - mx, canvas_top + vy + vh - my, ink)

    stride = win_w * 3
    rows = b"".join(b"\x00" + bytes(buf[y * stride:(y + 1) * stride]) for y in range(win_h))
    ihdr = struct.pack(">IIBBBBB", win_w, win_h, 8, 2, 0, 0, 0)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
           + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b""))
    return png, win_w, win_h


def _renders(report: Path, outdir: Path, *, calibrated_canvas: bool = False) -> dict[str, tuple[int, int]]:
    """Genuine renders + manifest: real bytes, hashes, measured pixels."""
    outdir.mkdir(parents=True, exist_ok=True)
    info = report_context(report)
    mapping: dict[str, str] = {}
    files: dict[str, str] = {}
    pixels: dict[str, tuple[int, int]] = {}
    for page in info["pages"]:
        canvas = page.get("canvas") or [1280, 720]
        if calibrated_canvas:
            png, width, height = _calibrated_scene_png(page)
        else:
            width, height = int(canvas[0]) * 2, int(canvas[1]) * 2
            png = _png(width, height)
        name = f"{page['id']}.png"
        (outdir / name).write_bytes(png)
        mapping[page["id"]] = name
        files[name] = hashlib.sha256(png).hexdigest()
        pixels[page["id"]] = (width, height)
    first = pixels[info["pages"][0]["id"]]
    canvas0 = info["pages"][0].get("canvas") or [1280, 720]
    if calibrated_canvas:
        from vqs.visual.canvas import extract_report_canvases

        expected_pages = [p["id"] for p in info["pages"]]
        proof = extract_report_canvases(outdir, expected_pages, (int(canvas0[0]), int(canvas0[1])))
        assert proof["status"] == "complete"
        manifest: dict = {
            "source_sha256": source_digest(report),
            "page_images": mapping, "files": files,
            "calibration": {
                "canvas_width": int(canvas0[0]),
                "canvas_height": int(canvas0[1]), "scale": 1,
                "method": "bridge-page-identity",
                "geometry_calibration": "blocked",
                "geometry_reason": "u6-calibrated-canvas-fixture",
            },
            "canvas_review": {
                "status": "complete",
                "method": "desktop-dotted-page-boundary-v1",
                "proof_file": "canvas-evidence.json",
                "page_images": {pid: proof["pages"][pid]["canvas_image"] for pid in expected_pages},
                "files": {proof["pages"][pid]["canvas_image"]: proof["pages"][pid]["canvas_sha256"] for pid in expected_pages},
                "pixels": {pid: proof["pages"][pid]["canvas_pixels"] for pid in expected_pages},
            },
            "data_readiness": {"populated": True, "method": "u6-test-double"},
        }
    else:
        manifest = {
            "source_sha256": source_digest(report),
            "page_images": mapping, "files": files,
            "calibration": {
                "canvas_width": int(canvas0[0]),
                "canvas_height": int(canvas0[1]), "scale": 2,
                "png_pixels": f"{first[0]}x{first[1]}",
                "viewport": f"{first[0]}x{first[1]}@2x",
                "method": "u6-test-double",
            },
            "data_readiness": {"populated": True, "method": "u6-test-double"},
        }
    (outdir / "capture-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return pixels


def _bundle(tmp_path: Path, name: str = "rep") -> tuple[Path, Path, Path]:
    report = tmp_path / f"{name}.Report"
    shutil.copytree(FIXTURES / "mini_report", report)
    renders = tmp_path / f"{name}-renders"
    _renders(report, renders)
    out = tmp_path / f"{name}-bundle"
    pack(str(report), str(renders), str(out), FIXER)
    return report, renders, out


class _SyntheticReviewer:
    """Explicit test fake: canned typed observations; sees no pixels."""

    def __init__(self, reviewer_id: str = "synth-reviewer",
                 observations: list | None = None,
                 error: Exception | None = None) -> None:
        self.reviewer_id = reviewer_id
        self.observations = observations if observations is not None else []
        self.error = error
        self.seen: list[str] = []

    def review(self, bundle_dir: str) -> dict:
        self.seen.append(bundle_dir)
        if self.error is not None:
            raise self.error
        return {"observations": [dict(item) for item in self.observations]}


def test_reviewer_pass_record_binds_verified_renders(
        tmp_path: Path) -> None:
    """Clean observations seal with the exact verified render hashes."""
    _report, _renders, out = _bundle(tmp_path)
    observations = [{"page_id": "P1", "check": "synthetic-layout",
                     "verdict": "pass"}]
    record = review_bundle(bundle_dir=str(out),
                           reviewer=_SyntheticReviewer(
                               observations=observations),
                           reviewer_id="synth-reviewer", fixer_id=FIXER)
    assert record["visual"] == "pass"
    assert record["tally"] == {"pass": 1, "fail": 0, "blocked": 0}
    assert record["reviewer"] == "synth-reviewer"
    assert record["observations"] == [
        {"page_id": "P1", "check": "synthetic-layout", "verdict": "pass",
         "detail": None}]
    for name, sha in record["renders"].items():
        assert (out / name).is_file()
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == sha
    assert record["source_sha256"] == source_digest(_report)


def test_reviewer_fixer_separation_refuses(tmp_path: Path) -> None:
    """The reviewer may never be the fixer, even with clean observations."""
    _report, _renders, out = _bundle(tmp_path)
    with pytest.raises(ReviewError, match="separation violated"):
        review_bundle(bundle_dir=str(out),
                      reviewer=_SyntheticReviewer(reviewer_id=FIXER),
                      reviewer_id=FIXER, fixer_id=FIXER)


@pytest.mark.parametrize("alias", [" Fixer-U6 ", "FIXER-U6", "fixer-u6 "])
def test_reviewer_fixer_alias_separation_refuses(tmp_path: Path,
                                                alias: str) -> None:
    """Case/padding aliases of the fixer are the fixer: refuse."""
    _report, _renders, out = _bundle(tmp_path)
    with pytest.raises(ReviewError, match="separation violated"):
        review_bundle(bundle_dir=str(out),
                      reviewer=_SyntheticReviewer(reviewer_id=alias),
                      reviewer_id=alias, fixer_id=FIXER)


def test_reviewer_claimed_identity_mismatch_refuses(tmp_path: Path) -> None:
    """A port cannot review under a claimed id it does not report.

    The seal must bind the reviewer that actually ran: a fixer port
    passing another reviewer's claimed id refuses before observing.
    """
    _report, _renders, out = _bundle(tmp_path)
    with pytest.raises(ReviewError, match="identity mismatch"):
        review_bundle(bundle_dir=str(out),
                      reviewer=_SyntheticReviewer(reviewer_id=FIXER),
                      reviewer_id="reviewer-bob", fixer_id=FIXER)
    with pytest.raises(ReviewError, match="identity mismatch"):
        review_bundle(bundle_dir=str(out),
                      reviewer=_SyntheticReviewer(),
                      reviewer_id="reviewer-bob", fixer_id=FIXER)


def test_resolve_reviewer_returns_stripped_identity() -> None:
    """Resolved ids seal canonical: surrounding padding is stripped."""
    port = _SyntheticReviewer(reviewer_id="  synth-reviewer  ")
    found, identity = resolve_reviewer(port)
    assert found is port
    assert identity == "synth-reviewer"


@pytest.mark.parametrize("observations", [
    [{"page_id": "P1", "check": "x", "verdict": "maybe"}],
    [{"page_id": "P9", "check": "x", "verdict": "pass"}],
    [{"page_id": "P1", "check": "x", "verdict": "pass"},
     {"page_id": "P1", "check": "x", "verdict": "fail"}],
    [{"page_id": "P1", "check": "", "verdict": "pass"}],
    [{"page_id": "P1", "check": "x"}],
    "not-a-list",
])
def test_malformed_observations_refuse(tmp_path: Path,
                                       observations: object) -> None:
    """Untyped verdicts, unknown pages, dups, and shapes never coerce."""
    _report, _renders, out = _bundle(tmp_path)
    with pytest.raises(ReviewError):
        review_bundle(bundle_dir=str(out),
                      reviewer=_SyntheticReviewer(
                          observations=observations),  # type: ignore[arg-type]
                      reviewer_id="synth-reviewer", fixer_id=FIXER)


def test_unsealable_observations_refuse(tmp_path: Path) -> None:
    """Observations must survive JSON sealing; exotic values refuse."""
    _report, _renders, out = _bundle(tmp_path)
    with pytest.raises(ReviewError, match="sealable"):
        review_bundle(bundle_dir=str(out),
                      reviewer=_SyntheticReviewer(observations=[
                          {"page_id": "P1", "check": "x", "verdict": "pass",
                           "detail": object()}]),
                      reviewer_id="synth-reviewer", fixer_id=FIXER)


def test_reviewer_crash_and_tampered_bundle_refuse(tmp_path: Path) -> None:
    """Port crashes and post-pack tampering refuse with precise reasons."""
    _report, _renders, out = _bundle(tmp_path)
    with pytest.raises(ReviewError, match="reviewer failed"):
        review_bundle(bundle_dir=str(out),
                      reviewer=_SyntheticReviewer(
                          error=RuntimeError("down")),
                      reviewer_id="synth-reviewer", fixer_id=FIXER)
    (out / "P1.png").write_bytes(_png(1280, 720))
    with pytest.raises(ReviewError, match="bundle invalid"):
        review_bundle(bundle_dir=str(out),
                      reviewer=_SyntheticReviewer(),
                      reviewer_id="synth-reviewer", fixer_id=FIXER)


def test_resolve_reviewer_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """None stays unconfigured; objects duck-check; paths import."""
    assert resolve_reviewer(None) == (None, None)
    port = _SyntheticReviewer()
    assert resolve_reviewer(port) == (port, "synth-reviewer")
    with pytest.raises(ReviewError):
        resolve_reviewer(object())
    with pytest.raises(ReviewError):
        resolve_reviewer("no.such.module:Missing")
    with pytest.raises(ReviewError):
        resolve_reviewer(42)
    module = types.ModuleType("u6_fake_mod")
    instance = _SyntheticReviewer()
    module.Fake = instance  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "u6_fake_mod", module)
    found, identity = resolve_reviewer("u6_fake_mod:Fake")
    assert found is instance and identity == "synth-reviewer"


def _desktop_config() -> dict:
    config = default_config()
    config["data_permissions"]["allow_desktop"] = True
    return config


def _stub_capture(monkeypatch: pytest.MonkeyPatch, *, calibrated_canvas: bool = True) -> None:
    """Replace the Bridge capture with genuine local bytes + manifest."""
    from datetime import UTC, datetime

    from vqs.evidence import digest as file_digest

    def _fake(name: str, report: str, renders: str, pid: int | None,
              record, adopted: dict, ctx: dict) -> dict:
        from vqs.coordinator import _stage

        _renders(Path(report), Path(renders), calibrated_canvas=calibrated_canvas)
        manifest_path = Path(renders) / "capture-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return record(_stage(name, "pass", evidence={
            "renders": renders,
            "source_sha256": manifest["source_sha256"],
            "pages": sorted(manifest["page_images"]),
            "capture_manifest_sha256": file_digest(manifest_path),
            "captured_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "desktop_pid": pid if isinstance(pid, int) and pid > 0 else 4242}))

    monkeypatch.setattr(coordinator_module, "_capture_stage", _fake)


def _ready(monkeypatch: pytest.MonkeyPatch) -> None:
    from vqs.powerbi import desktop

    monkeypatch.setattr(desktop, "desktop_spike_readiness",
                        lambda: {"verdict": "ready", "missing": []})


def _unmix_typography(report: Path) -> None:
    """U7: the handoff tests need a reviewable baseline.

    The shared mini_report mixes slicer textSize declarations with an
    unknown effective inherited value, which now (correctly) blocks the
    review before any runtime stage. Removing the redundant override
    leaves an all-default cohort that passes, so these tests exercise
    the handoff rather than the halt; mixed-cohort behavior is pinned
    by U7 rule/coordinator tests instead.
    """
    visual_file = (report / "definition" / "pages" / "P1" / "visuals"
                   / "slicerb" / "visual.json")
    doc = json.loads(visual_file.read_text(encoding="utf-8"))
    node = doc["visual"]["objects"]["header"]
    entries = node if isinstance(node, list) else [node]
    for entry in entries:
        props = entry.get("properties") if isinstance(entry, dict) else None
        if isinstance(props, dict):
            props.pop("textSize", None)
    visual_file.write_text(json.dumps(doc), encoding="utf-8")


def _align_u6_layout(report: Path) -> None:
    """Clean up mini_report's incidental 8px top-drift & 0px gutter for the U6 handoff test."""
    updates = {
        "titlebox": {"x": 24, "y": 16, "width": 600, "height": 80},
        "slicera": {"x": 648, "y": 16, "width": 296, "height": 80},
        "slicerb": {"x": 960, "y": 16, "width": 296, "height": 80},
        "cardx": {"x": 24, "y": 116, "width": 296, "height": 96},
        "slicerc": {"x": 24, "y": 232, "width": 296, "height": 80},
    }
    for vid, pos in updates.items():
        vf = report / "definition" / "pages" / "P1" / "visuals" / vid / "visual.json"
        doc = json.loads(vf.read_text(encoding="utf-8"))
        doc["position"].update(pos)
        vf.write_text(json.dumps(doc), encoding="utf-8")


def _run_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                reviewer: object, run_id: str,
                fixer_id: str = FIXER, *, bind_model: bool = True,
                calibrated_canvas: bool = True) -> dict:
    report = tmp_path / "Live.Report"
    shutil.copytree(FIXTURES / "mini_report", report)
    model = None
    if bind_model:
        model = tmp_path / "Live.SemanticModel"
        shutil.copytree(FIXTURES / "mini_model", model)
    _unmix_typography(report)
    _align_u6_layout(report)
    _ready(monkeypatch)
    _stub_capture(monkeypatch, calibrated_canvas=calibrated_canvas)
    return run_workflow(report_dir=str(report), model_dir=str(model) if model is not None else None,
                        mode="review",
                        scope="desktop", config=_desktop_config(),
                        run_root=str(tmp_path / "runs"), run_id=run_id,
                        pid=4242, fixer_id=fixer_id, reviewer=reviewer)


def _stages(envelope: dict) -> dict:
    return {entry["stage"]: entry for entry in envelope["stages"]}


def _composition_pass(page_id: str = "P1") -> list[dict]:
    from vqs.review.muse import PAGE_COMPOSITION_CHECKS

    return [
        {"page_id": page_id, "check": chk, "verdict": "pass"}
        for chk in PAGE_COMPOSITION_CHECKS
    ]


def test_coordinator_handoff_calls_configured_reviewer(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Runtime handoff packs, calls the port, and seals reviewer evidence."""
    reviewer = _SyntheticReviewer(observations=_composition_pass("P1"))
    envelope = _run_review(tmp_path, monkeypatch, reviewer, "u6-ok")
    stages = _stages(envelope)
    assert stages["readiness"]["status"] == "pass"
    assert stages["baseline_capture"]["status"] == "pass"
    assert stages["handoff"]["status"] == "pass"
    evidence = stages["handoff"]["evidence"]
    assert evidence["reviewer"] == "synth-reviewer"
    assert evidence["visual_acceptance"] == "pass"
    assert reviewer.seen == [evidence["bundle"]]
    run_dir = tmp_path / "runs" / "u6-ok"
    persisted = json.loads((run_dir / "reviewer.json").read_text(
        encoding="utf-8"))
    assert persisted["reviewer"] == "synth-reviewer"
    assert (hashlib.sha256((run_dir / "reviewer.json").read_bytes())
            .hexdigest() == evidence["reviewer_sha256"])
    assert envelope["summary"]["visual_acceptance"]["status"] == "pass"


def test_coordinator_handoff_without_reviewer_blocks(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing reviewer capability blocks visual acceptance precisely."""
    envelope = _run_review(tmp_path, monkeypatch, None, "u6-norev")
    stages = _stages(envelope)
    assert stages["handoff"]["status"] == "blocked"
    assert "no reviewer capability" in stages["handoff"]["reason"]
    assert envelope["verdict"] == "blocked"
    assert envelope["summary"]["outcome"] == "blocked"
    assert (envelope["summary"]["visual_acceptance"]["status"]
            == "blocked")


def test_coordinator_reviewer_fail_fails_acceptance_not_execution(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reviewer-found defects extend remaining findings; stages stay green."""
    reviewer = _SyntheticReviewer(observations=[
        *_composition_pass("P1"),
        {"page_id": "P1", "check": "synthetic-visual-overlap",
         "verdict": "fail"}])
    envelope = _run_review(tmp_path, monkeypatch, reviewer, "u6-fail")
    stages = _stages(envelope)
    assert stages["handoff"]["status"] == "pass"
    assert "reviewer:P1:synthetic-visual-overlap" in (
        envelope["summary"]["remaining_findings"])
    assert envelope["summary"]["visual_acceptance"]["status"] == "fail"
    assert envelope["verdict"] == "fail"
    assert envelope["summary"]["outcome"] == "not_accepted"


def test_coordinator_review_blocks_when_source_model_is_unbound(tmp_path, monkeypatch):
    reviewer = _SyntheticReviewer(observations=_composition_pass("P1"))
    envelope = _run_review(tmp_path, monkeypatch, reviewer, "u6-missing-model", bind_model=False)
    assert _stages(envelope)["handoff"]["status"] == "pass"
    assert envelope["verdict"] == "blocked"
    assert envelope["summary"]["acceptance"] is False


def test_coordinator_blocked_observation_blocks_handoff(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unevaluated observation blocks; unknown quality never passes."""
    reviewer = _SyntheticReviewer(observations=[
        {"page_id": "P1", "check": "synthetic-unseen",
         "verdict": "blocked"}])
    envelope = _run_review(tmp_path, monkeypatch, reviewer, "u6-blocked")
    stages = _stages(envelope)
    assert stages["handoff"]["status"] == "blocked"
    assert "could not evaluate" in stages["handoff"]["reason"]
    assert envelope["summary"]["visual_acceptance"]["status"] == "blocked"


def test_coordinator_reviewer_separation_blocks(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A reviewer identical to the fixer blocks the handoff."""
    reviewer = _SyntheticReviewer(reviewer_id=FIXER)
    envelope = _run_review(tmp_path, monkeypatch, reviewer, "u6-sep")
    stages = _stages(envelope)
    assert stages["handoff"]["status"] == "blocked"
    assert "separation violated" in stages["handoff"]["reason"]


def test_empty_reviewer_observations_block_visual_acceptance(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Zero observations are not evidence of any screenshot being reviewed."""
    reviewer = _SyntheticReviewer()
    envelope = _run_review(tmp_path, monkeypatch, reviewer, "u6-empty")
    stages = _stages(envelope)
    assert stages["handoff"]["status"] == "blocked"
    assert "zero observations" in stages["handoff"]["reason"]
    assert envelope["summary"]["visual_acceptance"]["status"] == "blocked"


def test_partial_page_coverage_is_rejected() -> None:
    """Passing one page can never certify a two-page verified bundle."""
    from vqs.review.port import _check_observations

    with pytest.raises(ReviewError, match="omitted required page"):
        _check_observations({"observations": [
            {"page_id": "P1", "check": "layout", "verdict": "pass"},
        ]}, ["P1", "P2"])
    complete = _check_observations({"observations": [
        {"page_id": "P1", "check": "layout", "verdict": "pass"},
        {"page_id": "P2", "check": "layout", "verdict": "pass"},
    ]}, ["P1", "P2"])
    assert len(complete) == 2


def test_empty_direct_review_bundle_rejected(tmp_path: Path) -> None:
    _report, _renders, out = _bundle(tmp_path)
    with pytest.raises(ReviewError, match="zero observations"):
        review_bundle(bundle_dir=str(out), reviewer=_SyntheticReviewer(),
                      reviewer_id="synth-reviewer", fixer_id=FIXER)
