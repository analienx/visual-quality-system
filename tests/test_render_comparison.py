"""Rendered before/after regression review: attribution and fail-closed cases.

Uses the committed fictional Contoso PBIR for real visual rectangles and real
source digests, plus controlled synthetic Desktop screenshots whose canvas the
measured extractor locates exactly. Every blocking condition has a test,
because a comparison that cannot be trusted must never read as "no regression".
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import zlib
from pathlib import Path

import pytest

from vqs.pbir import source_digest
from vqs.visual.compare import (
    ComparisonBlocked,
    _capture_files,
    _compare_page,
    _manifest_geometry,
    compare_renders,
    comparison_digest,
)

FIXTURE = (Path(__file__).resolve().parents[1] / "examples" /
           "contoso-retail" / "Contoso Retail.Report")
PAGE = "Executive_overview"
EDITED = "card-b8ef7dc2"          # x 336, y 104, w 296, h 96
CANVAS = (1280, 720)              # the fixture's PBIR canvas
# `_dotted_width` always reports a multiple of the 6px dash period, so the
# synthetic page edge is 1920px wide: an exact, uniform 3/2 scale onto the
# 1280x720 PBIR canvas. Marks below are therefore in *canvas pixels*, which
# are PBIR units x 3/2.
SCALE = 3, 2
PAGE_W, PAGE_H = 1920, 1080
IMG_W, IMG_H = 1980, 1200
TOP_Y = 60                        # dotted page edge row in the synthetic host
STROKE = 3
CROP_TOP = TOP_Y + STROKE         # 63; canvas row 0 sits here
# PBIR y 200..216 is a band no visual on this page covers (the cards end at
# y=200, the next row starts at y=216) and PBIR x=100 is clear there.
GAP = (150, 304, 190, 312)                 # PBIR ~(100, 202.7)-(126.7, 208)
# card-b8ef7dc2 is PBIR x 336..632, y 104..200 -> canvas 504..948, 156..300.
INSIDE_EDITED = (520, 170, 560, 190)
JUST_OUTSIDE_EDITED = (948, 170, 952, 190)  # 4px past its right edge


def _chunk(tag: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + tag + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xffffffff))


def _scene(path: Path, *, marks=(), seam: bool = True) -> Path:
    """A Desktop host frame whose page edge measures exactly 1920x1080.

    `marks` are canvas-relative boxes painted in a distinct colour, so a
    test can place a rendered difference at a chosen place on the page.
    Rows are assembled from prebuilt templates: a per-pixel Python loop
    over two million pixels per image would dominate the test run.
    """
    bottom_y = TOP_Y + STROKE + PAGE_H
    plain = bytearray([255, 255, 255] * IMG_W)
    if seam:
        plain[3 * (PAGE_W + 1):3 * (PAGE_W + 2)] = bytes([209, 213, 219])
        for x in range(PAGE_W + 2, IMG_W):
            plain[3 * x:3 * x + 3] = bytes([249, 250, 251])
    dotted = bytearray(plain)
    for x in range(PAGE_W):
        if x % 6 in (2, 3, 4):
            dotted[3 * x:3 * x + 3] = bytes([75, 85, 99])
    content = bytearray(plain)          # identical in every capture
    for x in range(25, 180):
        content[3 * x:3 * x + 3] = bytes([12, 75, 170])
    painted: dict[int, list[tuple[int, int]]] = {}
    for x0, y0, x1, y1 in marks:
        for y in range(y0, y1):
            painted.setdefault(CROP_TOP + y, []).append((x0, x1))
    data = bytearray()
    for y in range(IMG_H):
        if TOP_Y <= y < TOP_Y + STROKE or bottom_y <= y < bottom_y + STROKE:
            row = dotted
        elif y == CROP_TOP + 600:
            row = content
        else:
            row = plain
        if y in painted:
            row = bytearray(row)
            for x0, x1 in painted[y]:
                for x in range(x0, x1):
                    row[3 * x:3 * x + 3] = bytes([200, 30, 40])
        data.append(0)
        data.extend(row)
    head = struct.pack(">IIBBBBB", IMG_W, IMG_H, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", head)
                     + _chunk(b"IDAT", zlib.compress(bytes(data), 6))
                     + _chunk(b"IEND", b""))
    return path


def _capture(renders: Path, report: Path, *, marks=(), pages=(PAGE,),
             seam: bool = True, **overrides) -> Path:
    renders.mkdir(parents=True, exist_ok=True)
    images = {}
    for page in pages:
        _scene(renders / f"{page}.png",
               marks=marks if page == PAGE else (), seam=seam)
        images[page] = f"{page}.png"
    manifest = {
        "source_sha256": source_digest(report),
        "page_images": images,
        "files": {name: hashlib.sha256((renders / name).read_bytes()).hexdigest()
                  for name in images.values()},
        "pixels": {page: [IMG_W, IMG_H] for page in pages},
        "canvas": list(CANVAS),
        "scale": 1,
        "bridge_version": [1, 0, 0],
        "desktop": {"desktop_version": "2.159"},
        "calibration": {"canvas_width": CANVAS[0],
                        "canvas_height": CANVAS[1], "scale": 1},
        "modeling": {"status": "ready"},
        "data_readiness": {"populated": True, "rowcount": 42,
                           "query_hash": "a" * 64,
                           "method": "modeling-mcp:repeat-query"},
    }
    manifest.update(overrides)
    (renders / "capture-manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")
    return renders


def _edit_visual(report: Path, page: str = PAGE, visual: str = EDITED) -> None:
    """A real, benign PBIR edit, so this visual counts as edited."""
    path = report / f"definition/pages/{page}/visuals/{visual}/visual.json"
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    doc.setdefault("visual", {}).setdefault("objects", {})
    doc["visual"]["objects"].setdefault("general", [{}])
    doc["visual"]["objects"]["general"][0].setdefault("properties", {})
    doc["visual"]["objects"]["general"][0]["properties"]["vqsTestMarker"] = {
        "expr": {"Literal": {"Value": "'edited'"}}}
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


@pytest.fixture
def pair(tmp_path: Path):
    """A baseline report and an edited candidate, both real PBIR trees."""
    base = tmp_path / "base.Report"
    cand = tmp_path / "cand.Report"
    shutil.copytree(FIXTURE, base)
    shutil.copytree(FIXTURE, cand)
    # A single-page disposable fixture keeps the synthetic pixel tests fast.
    # The committed fictional report itself is never modified.
    for report in (base, cand):
        for page in (report / "definition/pages").iterdir():
            if page.is_dir() and page.name != PAGE:
                shutil.rmtree(page)
    _edit_visual(cand)
    assert source_digest(base) != source_digest(cand)
    return base, cand


def _run(tmp_path, base, cand, *, base_marks=(), cand_marks=(), **kw):
    b = _capture(tmp_path / "b", base, marks=base_marks,
                 **kw.pop("base_overrides", {}))
    c = _capture(tmp_path / "c", cand, marks=cand_marks,
                 **kw.pop("cand_overrides", {}))
    return compare_renders(b, c, baseline_report=base,
                           candidate_report=cand, **kw)


# --- positive: difference confined to the visual that was edited ------

def test_difference_inside_the_edited_visual_passes(tmp_path, pair):
    base, cand = pair
    result = _run(tmp_path, base, cand, cand_marks=(INSIDE_EDITED,))
    assert result["verdict"] == "blocked", result
    page = result["pages"][0]
    assert page["pixels_changed"] == 40 * 20
    assert page["pixels_unexplained"] == 0
    assert page["edited_visuals"] == [EDITED]
    assert "unexplained_box" not in page
    assert result["data_proof"]["query_hash"] == "a" * 64
    assert result["declared_margin_px"] == 0
    assert len(comparison_digest(result)) == 64


def test_identical_renders_pass_and_say_so(tmp_path, pair):
    base, cand = pair
    result = _run(tmp_path, base, cand)
    assert result["verdict"] == "blocked"
    assert result["pages_changed"] == []
    assert result["pages"][0]["reason"] == "rendered identically"


# --- negative: a rendered change the source does not explain ----------

def test_change_outside_every_edited_visual_fails(tmp_path, pair):
    """The core guarantee: an unexplained rendered regression is a failure."""
    base, cand = pair
    result = _run(tmp_path, base, cand, cand_marks=(GAP,))
    assert result["verdict"] == "blocked", result
    page = result["pages"][0]
    assert page["status"] == "fail"
    assert page["pixels_unexplained"] == 40 * 8
    assert page["unexplained_box"] == [150, 304, 189, 311]
    assert "outside every visual" in page["reason"]
    assert result["pages_failed"] == [PAGE]


def test_change_with_no_edited_visual_fails(tmp_path):
    """Pixels moved although the candidate edited nothing on that page."""
    base = tmp_path / "base.Report"
    cand = tmp_path / "cand.Report"
    shutil.copytree(FIXTURE, base)
    shutil.copytree(FIXTURE, cand)
    for report in (base, cand):
        for page in (report / "definition/pages").iterdir():
            if page.is_dir() and page.name not in (PAGE, "Products_brands"):
                shutil.rmtree(page)
    # Edit a *different* page, so this page has no edited visual at all.
    _edit_visual(cand, page="Products_brands", visual="product-opportunity")
    pages = (PAGE, "Products_brands")
    result = _run(tmp_path, base, cand, cand_marks=(INSIDE_EDITED,),
                  base_overrides={"pages": pages}, cand_overrides={"pages": pages})
    assert result["verdict"] == "blocked"
    page = next(item for item in result["pages"] if item["page"] == PAGE)
    assert page["edited_visuals"] == []
    assert "no visual on this page was edited" in page["reason"]


def test_declared_margin_is_recorded_and_bounded(tmp_path, pair):
    base, cand = pair
    # One pixel outside the edited rect: refused at margin 0...
    just_outside = JUST_OUTSIDE_EDITED
    strict = _run(tmp_path / "s", base, cand, cand_marks=(just_outside,))
    assert strict["verdict"] == "blocked"
    assert strict["pages"][0]["status"] == "fail"
    # ...and attributable only when a tolerance is explicitly declared.
    lenient = _run(tmp_path / "l", base, cand,
                   cand_marks=(just_outside,), margin=4)
    assert lenient["verdict"] == "blocked"
    assert lenient["pages"][0]["status"] == "pass"
    assert lenient["declared_margin_px"] == 4


def test_design_edge_margin_admits_one_pixel_and_nothing_further(tmp_path, pair):
    """A declared 1 px antialias spill admits exactly one pixel (Desktop 2.159 evidence)."""
    base, cand = pair
    one_px = (948, 170, 949, 190)
    spill = _run(tmp_path / "one", base, cand, cand_marks=(one_px,), margin=1)
    assert spill["pages"][0]["status"] == "pass" and spill["declared_margin_px"] == 1
    # Negative control: two or more pixels past the edge stays unexplained.
    beyond = _run(tmp_path / "two", base, cand, cand_marks=(JUST_OUTSIDE_EDITED,), margin=1)
    assert beyond["pages"][0]["status"] == "fail"


def test_design_edge_margin_of_two_admits_two_pixels_not_three(tmp_path, pair):
    """Owner-approved 2 px edge margin (#216): 2 px past the edge passes, 3 px fails."""
    base, cand = pair
    two_px = (948, 170, 950, 190)
    assert _run(tmp_path / "two", base, cand, cand_marks=(two_px,), margin=2)["pages"][0]["status"] == "pass"
    three_px = (948, 170, 951, 190)
    assert _run(tmp_path / "three", base, cand, cand_marks=(three_px,), margin=2)["pages"][0]["status"] == "fail"


TOL = {"max_level": 2, "max_fraction": 0.005}


def _tol_page(changes, *, size=(100, 100)):
    """A grey page; ``changes`` maps (x, y) to a per-channel level shift."""
    w, h = size
    frame = {"crop": [0, 0, w, h], "source_sha256": "a" * 64, "effective_scale": "1"}
    base = bytearray([120] * (w * h * 3))
    cand = bytearray(base)
    for (x, y), shift in changes.items():
        cand[(y * w + x) * 3] = 120 + shift
    return (frame, w, h, 3, bytes(base)), (frame, w, h, 3, bytes(cand))


# An unedited 60x60 visual (area 3600, 0.5% = 18 px) next to an edited one.
UNEDITED = [("map", (0, 0, 60, 60))]
EDITED_BOX = [(70, 0, 100, 60)]


def test_tolerance_admits_small_level_changes_inside_an_unedited_visual():
    base, cand = _tol_page({(10 + i, 10): 1 for i in range(15)} | {(30, 30): 2})
    entry = _compare_page("P", base, cand, EDITED_BOX, UNEDITED, TOL)
    assert entry["status"] == "pass" and entry["pixels_unexplained"] == 0
    assert entry["pixels_tolerated"] == 16
    assert entry["tolerated"] == [{"visual": "map", "pixels": 16, "max_level": 2,
                                   "fraction": round(16 / 3600, 6), "box": [10, 10, 30, 30]}]
    assert "tolerated" in entry["reason"]
    # Without a declared tolerance the same pixels stay unexplained.
    strict = _compare_page("P", base, cand, EDITED_BOX)
    assert strict["status"] == "fail" and "pixels_tolerated" not in strict


@pytest.mark.parametrize("changes, reason", [
    ({(10, 10): 3}, "three levels"),
    ({(65, 10): 1}, "between visuals (page background)"),
    ({(x, 20): 1 for x in range(19)}, "broad change above 0.5% of the visual"),
])
def test_tolerance_negative_controls_stay_unexplained(changes, reason):
    base, cand = _tol_page(changes)
    entry = _compare_page("P", base, cand, EDITED_BOX, UNEDITED, TOL)
    assert entry["status"] == "fail", reason
    assert entry["pixels_unexplained"] == len(changes), reason
    assert entry["pixels_tolerated"] == 0, reason


def test_tolerance_assigns_a_pixel_to_the_innermost_visual():
    """A tiny visual inside a large one must not borrow the large one's budget."""
    nested = [("big", (0, 0, 60, 60)), ("tiny", (10, 10, 20, 20))]   # tiny: 100 px, budget 0.5
    base, cand = _tol_page({(12, 12): 1})
    entry = _compare_page("P", base, cand, EDITED_BOX, nested, TOL)
    assert entry["status"] == "fail" and entry["pixels_unexplained"] == 1


@pytest.mark.parametrize("bad", [{"max_level": 2}, {"max_level": 2.0, "max_fraction": 0.005},
                                 {"max_level": 2, "max_fraction": 1.0}, {"max_level": True, "max_fraction": 0.1},
                                 {"max_level": 2, "max_fraction": 0.005, "extra": 1}, [2, 0.005]])
def test_tolerance_must_be_declared_exactly(tmp_path, bad):
    from vqs.visual.compare import _compare_renders

    with pytest.raises(ComparisonBlocked, match="tolerance must declare"):
        _compare_renders(tmp_path, tmp_path, baseline_report=tmp_path,
                         candidate_report=tmp_path, tolerance=bad)


@pytest.mark.parametrize("bad", [-1, 1.5, True, "2", None])
def test_margin_must_be_a_non_negative_integer(tmp_path, pair, bad):
    base, cand = pair
    with pytest.raises(ComparisonBlocked, match="non-negative integer"):
        _run(tmp_path, base, cand, margin=bad)


# --- blocked: the comparison cannot be trusted ------------------------

def test_unproven_data_population_blocks(tmp_path, pair):
    """A cache-less report renders (Blank) and still captures."""
    base, cand = pair
    with pytest.raises(ComparisonBlocked, match="data_population: unproven"):
        _run(tmp_path, base, cand, cand_overrides={
            "modeling": {"status": "skipped",
                         "data_population": "unproven"}})


def test_missing_data_readiness_blocks(tmp_path, pair):
    base, cand = pair
    manifest = {"modeling": {"status": "ready"}}
    with pytest.raises(ComparisonBlocked, match="no data_readiness"):
        _run(tmp_path, base, cand,
             cand_overrides={**manifest, "data_readiness": None})


def test_unpopulated_report_blocks(tmp_path, pair):
    base, cand = pair
    with pytest.raises(ComparisonBlocked, match="not populated"):
        _run(tmp_path, base, cand, cand_overrides={
            "data_readiness": {"populated": False, "query_hash": "a" * 64}})


def test_different_data_between_captures_blocks(tmp_path, pair):
    """Different data means a pixel difference is not attributable."""
    base, cand = pair
    with pytest.raises(ComparisonBlocked, match="different readiness probe"):
        _run(tmp_path, base, cand, cand_overrides={
            "data_readiness": {"populated": True, "query_hash": "b" * 64}})


def test_missing_query_hash_blocks(tmp_path, pair):
    base, cand = pair
    with pytest.raises(ComparisonBlocked, match="no query_hash"):
        _run(tmp_path, base, cand, cand_overrides={
            "data_readiness": {"populated": True}})


def test_capture_bound_to_another_revision_blocks(tmp_path, pair):
    """A stale capture must never be compared as if it were current."""
    base, cand = pair
    with pytest.raises(ComparisonBlocked, match="stale evidence"):
        _run(tmp_path, base, cand,
             cand_overrides={"source_sha256": "c" * 64})


def test_same_revision_on_both_sides_blocks(tmp_path, pair):
    base, _cand = pair
    with pytest.raises(ComparisonBlocked, match="same source revision"):
        _run(tmp_path, base, base)


def test_replaced_capture_must_not_be_treated_as_current(tmp_path, pair):
    """A copied-over PNG must not inherit a source binding from its manifest."""
    base, cand = pair
    b = _capture(tmp_path / "b", base)
    c = _capture(tmp_path / "c", cand, marks=(GAP,))
    manifest_path = c / "capture-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    image = c / f"{PAGE}.png"
    manifest["files"][image.name] = hashlib.sha256(image.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    shutil.copyfile(b / image.name, image)
    with pytest.raises(ComparisonBlocked, match="hash|digest"):
        compare_renders(b, c, baseline_report=base, candidate_report=cand)


def test_omitted_edited_page_blocks(tmp_path):
    """Matching partial captures do not prove coverage of the report."""
    base = tmp_path / "base.Report"
    cand = tmp_path / "cand.Report"
    shutil.copytree(FIXTURE, base)
    shutil.copytree(FIXTURE, cand)
    _edit_visual(cand, page="Products_brands", visual="product-opportunity")
    b = _capture(tmp_path / "b", base)
    c = _capture(tmp_path / "c", cand)
    with pytest.raises(ComparisonBlocked, match="page inventory|missing pages"):
        compare_renders(b, c, baseline_report=base, candidate_report=cand)


def test_same_row_count_does_not_prove_data_parity(tmp_path, pair):
    """The live readiness hash contains COUNTROWS, not the report answers."""
    base, cand = pair
    result = _run(tmp_path, base, cand)
    assert result["verdict"] == "blocked"
    assert "data" in result["note"].lower()


@pytest.mark.parametrize("bad_files", [None, [], {}, {"p.png": []},
                                       {"p.png": "g" * 64}])
def test_missing_or_wrong_shaped_capture_hash_blocks(tmp_path, bad_files):
    """A path alone never binds screenshot bytes to a capture."""
    (tmp_path / "p.png").write_bytes(b"synthetic bytes")
    manifest = {"page_images": {"P": "p.png"}, "files": bad_files}
    with pytest.raises(ComparisonBlocked, match="hash"):
        _capture_files(tmp_path, manifest, {"P"}, "baseline")


@pytest.mark.parametrize("name", ["../outside.png", "C:/outside.png",
                                   "subdir/image.png", "p.jpg"])
def test_unsafe_capture_filename_blocks(tmp_path, name):
    manifest = {"page_images": {"P": name}, "files": {name: "a" * 64}}
    with pytest.raises(ComparisonBlocked, match="unsafe"):
        _capture_files(tmp_path, manifest, {"P"}, "baseline")


def test_one_capture_cannot_stand_in_for_two_pages(tmp_path):
    path = tmp_path / "p.png"
    path.write_bytes(b"synthetic bytes")
    manifest = {"page_images": {"P1": path.name, "P2": path.name},
                "files": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()}}
    with pytest.raises(ComparisonBlocked, match="duplicate"):
        _capture_files(tmp_path, manifest, {"P1", "P2"}, "baseline")


def test_hardlinked_capture_cannot_stand_in_for_two_pages(tmp_path):
    first = tmp_path / "p1.png"
    second = tmp_path / "p2.png"
    first.write_bytes(b"synthetic bytes")
    try:
        os.link(first, second)
    except OSError as exc:
        pytest.skip(f"hard links unavailable: {exc}")
    sha = hashlib.sha256(first.read_bytes()).hexdigest()
    manifest = {"page_images": {"P1": first.name, "P2": second.name},
                "files": {first.name: sha, second.name: sha}}
    with pytest.raises(ComparisonBlocked, match="duplicate"):
        _capture_files(tmp_path, manifest, {"P1", "P2"}, "baseline")


def test_capture_modified_during_comparison_blocks(tmp_path, pair, monkeypatch):
    from vqs.visual import compare

    base, cand = pair
    b = _capture(tmp_path / "b", base)
    c = _capture(tmp_path / "c", cand)
    original = compare._compare_page

    def change_after_measurement(*args, **kwargs):
        result = original(*args, **kwargs)
        (c / f"{PAGE}.png").write_bytes(b"replaced while comparing")
        return result

    monkeypatch.setattr(compare, "_compare_page", change_after_measurement)
    with pytest.raises(ComparisonBlocked, match="hash mismatch"):
        compare_renders(b, c, baseline_report=base, candidate_report=cand)


def test_matching_counts_with_different_scopes_remain_blocked(tmp_path, pair):
    base, cand = pair
    a = {"populated": True, "query_hash": "a" * 64, "probe_table": "Sales",
         "scope": {"roles": ["Europe"]}}
    b = {"populated": True, "query_hash": "a" * 64, "probe_table": "Costs",
         "scope": {"roles": ["America"]}}
    result = _run(tmp_path, base, cand,
                  base_overrides={"data_readiness": a},
                  cand_overrides={"data_readiness": b})
    assert result["verdict"] == "blocked"
    assert "data parity" in result["note"].lower()


def test_capture_canvas_must_match_report_source(tmp_path, pair):
    base, cand = pair
    wrong = {"canvas": [1024, 576], "calibration": {
        "canvas_width": 1024, "canvas_height": 576, "scale": 1}}
    with pytest.raises(ComparisonBlocked, match="source page inventory"):
        _run(tmp_path, base, cand, base_overrides=wrong, cand_overrides=wrong)


def test_comparison_accepts_actual_capture_manifest_shape(tmp_path, pair):
    """The live producer stores geometry under desktop/calibration."""
    base, cand = pair
    b = _capture(tmp_path / "b", base)
    c = _capture(tmp_path / "c", cand, marks=(INSIDE_EDITED,))
    for root in (b, c):
        path = root / "capture-manifest.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.pop("canvas")
        doc.pop("scale")
        doc["desktop"]["scale"] = 1
        path.write_text(json.dumps(doc), encoding="utf-8")
    result = compare_renders(b, c, baseline_report=base, candidate_report=cand)
    assert result["verdict"] == "blocked"
    assert result["pages_compared"] == 1
    assert result["pages"][0]["pixels_changed"] == 40 * 20


def test_mixed_page_canvases_use_each_source_page(tmp_path):
    """Mixed dimensions are measured independently and source-bound."""
    base = tmp_path / "base.Report"
    cand = tmp_path / "cand.Report"
    shutil.copytree(FIXTURE, base)
    shutil.copytree(FIXTURE, cand)
    pages = (PAGE, "Products_brands")
    for report in (base, cand):
        for page in (report / "definition/pages").iterdir():
            if page.is_dir() and page.name not in pages:
                shutil.rmtree(page)
        page_path = report / "definition/pages/Products_brands/page.json"
        page = json.loads(page_path.read_text(encoding="utf-8-sig"))
        page["width"], page["height"] = 640, 360
        page_path.write_text(json.dumps(page), encoding="utf-8")
    _edit_visual(cand)
    b = _capture(tmp_path / "b", base, pages=pages)
    c = _capture(tmp_path / "c", cand, pages=pages, marks=(INSIDE_EDITED,))
    for root in (b, c):
        path = root / "capture-manifest.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.pop("canvas")
        doc.pop("scale")
        doc["desktop"]["scale"] = 1
        doc["calibration"]["page_canvases"] = {
            PAGE: [1280, 720], "Products_brands": [640, 360]}
        path.write_text(json.dumps(doc), encoding="utf-8")
    result = compare_renders(b, c, baseline_report=base, candidate_report=cand)
    assert result["verdict"] == "blocked"
    assert result["pages_compared"] == 2
    assert {item["page"]: item["effective_scale"] for item in result["pages"]} == {
        PAGE: "3/2", "Products_brands": "3"}


@pytest.mark.parametrize("page_canvases", [None, [], {"P1": [1280, 720]},
    {"P1": [1280, 720], "P2": [640, 361]},
    {"P1": [1280, 720], "P2": [True, 360]}])
def test_mixed_page_geometry_requires_exact_source_inventory(page_canvases):
    inventory = {"P1": (1280, 720), "P2": (640, 360)}
    manifest = {"desktop": {"scale": 1}, "calibration": {
        "scale": 1, "canvas_width": 1280, "canvas_height": 720,
        "page_canvases": page_canvases}}
    with pytest.raises(ComparisonBlocked, match="canvas|inventory"):
        _manifest_geometry(manifest, inventory, "baseline")


def test_conflicting_scale_declarations_block():
    manifest = {"desktop": {"scale": 2}, "calibration": {
        "scale": 1, "canvas_width": 1280, "canvas_height": 720}}
    with pytest.raises(ComparisonBlocked, match="scale"):
        _manifest_geometry(manifest, {"P1": (1280, 720)}, "baseline")


def test_null_per_page_geometry_blocks_even_for_one_page():
    manifest = {"desktop": {"scale": 1}, "calibration": {
        "scale": 1, "canvas_width": 1280, "canvas_height": 720,
        "page_canvases": None}}
    with pytest.raises(ComparisonBlocked, match="canvas inventory"):
        _manifest_geometry(manifest, {"P1": (1280, 720)}, "baseline")


def test_comparison_normalizes_grayscale_and_counts_alpha_changes():
    """Equivalent channels compare equally; changed alpha is not discarded."""
    frame = {"crop": [0, 0, 1, 1], "source_sha256": "a" * 64,
             "effective_scale": "1"}
    grey = (frame, 1, 1, 1, bytes([80]))
    rgb = (frame, 1, 1, 3, bytes([80, 80, 80]))
    transparent = (frame, 1, 1, 4, bytes([80, 80, 80, 0]))
    assert _compare_page("P", grey, rgb, [])["pixels_changed"] == 0
    assert _compare_page("P", rgb, transparent, [])["pixels_unexplained"] == 1


def test_page_set_difference_blocks(tmp_path, pair):
    base, cand = pair
    b = _capture(tmp_path / "b", base, pages=(PAGE,))
    c = _capture(tmp_path / "c", cand, pages=(PAGE, "Products_brands"))
    with pytest.raises(ComparisonBlocked, match="page sets differ"):
        compare_renders(b, c, baseline_report=base, candidate_report=cand)


def test_canvas_difference_blocks(tmp_path, pair):
    base, cand = pair
    with pytest.raises(ComparisonBlocked, match="PBIR canvas differs"):
        _run(tmp_path, base, cand, cand_overrides={"canvas": [1024, 576]})


def test_scale_difference_blocks(tmp_path, pair):
    base, cand = pair
    with pytest.raises(ComparisonBlocked, match="capture scale differs"):
        _run(tmp_path, base, cand, cand_overrides={"scale": 2})


def test_unmeasurable_canvas_blocks(tmp_path, pair):
    """A changed page whose canvas cannot be located is blocked, not passed."""
    base, cand = pair
    b = _capture(tmp_path / "b", base)
    c = _capture(tmp_path / "c", cand, marks=(INSIDE_EDITED,), seam=False)
    with pytest.raises(ComparisonBlocked, match="canvas not measurable"):
        compare_renders(b, c, baseline_report=base, candidate_report=cand)


@pytest.mark.parametrize(("body", "needle"), [
    (None, "unreadable"),
    ("not json", "malformed"),
    ("[]", "not an object"),
    ('{"source_sha256": "short"}', "lacks a usable source digest"),
    ('{"source_sha256": "' + "a" * 64 + '", "page_images": {}}',
     "lacks a usable source digest"),
    ('{"source_sha256": "' + "a" * 64 + '", "page_images": {"p": "p.png"},'
     ' "canvas": [0, 720]}', "lacks a usable source digest"),
])
def test_malformed_manifest_blocks(tmp_path, pair, body, needle):
    """Wrong-shaped but valid JSON must block, never crash."""
    base, cand = pair
    b = _capture(tmp_path / "b", base)
    c = _capture(tmp_path / "c", cand)
    target = c / "capture-manifest.json"
    if body is None:
        target.unlink()
    else:
        target.write_text(body, encoding="utf-8")
    with pytest.raises(ComparisonBlocked, match=needle):
        compare_renders(b, c, baseline_report=base, candidate_report=cand)


# --- CLI: return blocked while data parity remains unproven -----------

def test_cli_exit_codes_and_out_file(tmp_path, pair, capsys):
    from vqs.cli import main

    base, cand = pair
    b = _capture(tmp_path / "b", base)
    ok = _capture(tmp_path / "ok", cand, marks=(INSIDE_EDITED,))
    bad = _capture(tmp_path / "bad", cand, marks=(GAP,))

    out = tmp_path / "comparison.json"
    code = main(["compare-renders", str(b), str(ok),
                 "--baseline-report", str(base),
                 "--candidate-report", str(cand), "--out", str(out)])
    printed = json.loads(capsys.readouterr().out)
    assert code == 2
    assert printed["verdict"] == "blocked"
    assert printed["schema"] == "vqs.render-comparison/1"
    assert json.loads(out.read_text(encoding="utf-8"))["verdict"] == "blocked"

    code = main(["compare-renders", str(b), str(bad),
                 "--baseline-report", str(base),
                 "--candidate-report", str(cand)])
    printed = json.loads(capsys.readouterr().out)
    assert code == 2
    assert printed["verdict"] == "blocked"
    assert printed["pages_failed"] == [PAGE]

    blocked = _capture(tmp_path / "blocked", cand,
                       modeling={"status": "skipped",
                                 "data_population": "unproven"})
    code = main(["compare-renders", str(b), str(blocked),
                 "--baseline-report", str(base),
                 "--candidate-report", str(cand)])
    printed = json.loads(capsys.readouterr().out)
    assert code == 2
    assert printed["verdict"] == "blocked"
    assert "data_population: unproven" in printed["reason"]


def test_cli_accepts_pbip_paths(tmp_path, pair, capsys):
    """A user passes the .pbip they opened, not the inner *.Report folder."""
    from vqs.cli import main

    base, cand = pair
    # Give each report a sibling .pbip wrapper, as a real project has.
    for report in (base, cand):
        wrapper = report.parent / f"{report.stem}.pbip"
        wrapper.write_text(json.dumps({
            "version": "1.0",
            "artifacts": [{"report": {"path": report.name}}]}),
            encoding="utf-8")
    b = _capture(tmp_path / "b", base)
    c = _capture(tmp_path / "c", cand, marks=(INSIDE_EDITED,))
    code = main(["compare-renders", str(b), str(c),
                 "--baseline-report", str(base.parent / f"{base.stem}.pbip"),
                 "--candidate-report", str(cand.parent / f"{cand.stem}.pbip")])
    printed = json.loads(capsys.readouterr().out)
    assert code == 2, printed
    assert printed["verdict"] == "blocked"
    assert printed["pages"][0]["status"] == "pass"


# --- bounded preservation evidence for unedited visuals of any type -------

def _frame(pixels, w=40, h=30):
    raw = bytearray(b"\xff" * (w * h * 3))
    for (x, y), level in pixels.items():
        raw[(y * w + x) * 3] = 255 - level
    return ({"crop": [0, 0, w, h]}, w, h, 3, bytes(raw))


def _preserved(pixels, *, box=(5, 5, 25, 25), same=True, edited=()):
    from vqs.visual.compare import _preserved_within_tolerance

    return _preserved_within_tolerance(_frame({}), _frame(pixels), (box, box), same, list(edited), TOL)


def test_unedited_visual_within_tolerance_is_preserved_with_its_count():
    kept = _preserved({(6, 6): 2, (7, 6): 1})
    assert kept == {"tolerated_pixels": 2, "max_level": 2, "fraction": 0.005, "box": [5, 5, 25, 25]}


@pytest.mark.parametrize("case", ["three_levels", "broad", "moved", "near_edit"])
def test_preservation_negative_controls(case):
    pixels, kwargs = {(6, 6): 1}, {}
    if case == "three_levels":
        pixels = {(6, 6): 3}
    elif case == "broad":                      # 3 px of 400 > 0.5 %
        pixels = {(6, 6): 1, (7, 6): 1, (8, 6): 1}
    elif case == "moved":
        kwargs["same"] = False
    else:                                      # edited box 2 px away < 3 px placement slack
        kwargs["edited"] = [(27, 5, 35, 25)]
    assert _preserved(pixels, **kwargs) is None


def _rgba_frame(alpha_at=None, alpha=255, w=40, h=30):
    raw = bytearray(bytes((255,)) * (w * h * 4))
    if alpha_at is not None:
        raw[(alpha_at[1] * w + alpha_at[0]) * 4 + 3] = alpha
    return ({"crop": [0, 0, w, h]}, w, h, 4, bytes(raw))


@pytest.mark.parametrize("alpha,kept", [(255, True), (254, True), (0, False)])
def test_preservation_compares_alpha_like_the_page_diff(alpha, kept):
    # Review R8: a transparency change with identical RGB is a pixel change.
    from vqs.visual.compare import _preserved_within_tolerance

    box = (5, 5, 25, 25)
    found = _preserved_within_tolerance(_rgba_frame(), _rgba_frame((6, 6), alpha), (box, box), True, [], TOL)
    assert (found is not None) is kept
    # An opaque RGBA frame preserves against its RGB twin (missing alpha = 255).
    assert _preserved_within_tolerance(_frame({}), _rgba_frame(), (box, box), True, [], TOL)["tolerated_pixels"] == 0


def test_edited_visual_never_gets_preservation_status(tmp_path):
    """An edited visual on a page whose pixels pass is measured or held, never
    'unchanged_within_tolerance'; with no inspectable source it stays unmeasured."""
    from vqs.visual.compare import _observed_quality_delta

    base, cand = _frame({}, 60, 50), _frame({(6, 6): 1}, 60, 50)
    rects = {("p", "v"): {"x": 5, "y": 5, "width": 30, "height": 30}}
    entry = {"pixels_changed": 1, "pixels_unexplained": 0, "canvas_pixels": [60, 50],
             "changed_box": [6, 6, 6, 6], "edited_visuals": ["v"], "attributed_rects": []}
    observations = []
    _observed_quality_delta("p", base, cand, entry, rects, rects, tmp_path / "a", tmp_path / "b",
                            1, 1, {"pairs": 2, "pixels": float("inf")}, observations, TOL)
    assert [(o["status"], o["reason"][:6]) for o in observations] == [("unmeasured", "error:")]
    entry["edited_visuals"] = []
    observations.clear()
    _observed_quality_delta("p", base, cand, entry, rects, rects, tmp_path / "a", tmp_path / "b",
                            1, 1, {"pairs": 2, "pixels": float("inf")}, observations, TOL)
    assert [o["status"] for o in observations] == ["unchanged_within_tolerance"]
    # Its residual source is unreadable: recorded unknown, preservation kept.
    assert observations[0]["residual"] == {"basis": "single_frame_candidate", "status": "unknown"}


def test_preserved_unedited_visual_counts_toward_coverage_but_edited_unsupported_holds():
    from vqs.visual.candidate import select_observed_candidate

    scope = {"status": "presentation_only", "visuals": [["p", "e"], ["p", "u"]]}
    pages = [{"page": "p", "pixels_changed": 9, "pixels_unexplained": 0}]
    preserved = {"page": "p", "visual": "u", "status": "unchanged_within_tolerance"}
    edited_ok = {"page": "p", "visual": "e", "status": "measured"}
    edited_unsupported = {"page": "p", "visual": "e", "status": "unmeasured", "reason": "type_unsupported"}
    assert select_observed_candidate(scope, pages, [edited_ok, preserved], source_improved=True)[
        "action"] == "prefer_candidate_for_review"
    assert select_observed_candidate(scope, pages, [edited_unsupported, preserved], source_improved=True) == {
        "action": "hold_candidate", "reason": "affected visual coverage incomplete"}
    assert select_observed_candidate(scope, pages, [edited_ok], source_improved=True)[
        "action"] == "hold_candidate"


def test_preservation_needs_one_desktop_pid():
    from vqs.visual.compare import _preservation_tolerance
    tol, proof = {"max_level": 2, "max_fraction": 0.005}, {"query_hash": "a" * 64}
    same = _preservation_tolerance({"desktop": {"pid": 7}}, {"desktop": {"pid": 7}}, tol, proof, "s")
    assert same["context"] == {"desktop_pid": 7, "query_hash": "a" * 64, "snapshot_sha256": "s"}
    for base, cand in (({"desktop": {"pid": 7}}, {"desktop": {"pid": 8}}), ({}, {"desktop": {"pid": 7}}),
                       ({"desktop": {"pid": True}}, {"desktop": {"pid": True}}), ({"desktop": "x"}, {})):
        assert _preservation_tolerance(base, cand, tol, proof, None) is None
    assert _preservation_tolerance({"desktop": {"pid": 7}}, {"desktop": {"pid": 7}}, None, proof, None) is None
