"""v0.4.1 stabilization regression suite (P1-1..P1-4, P2-1..P2-2).

Covers positive paths and adversarial/negative controls for all six bounded
stabilization items identified during live two-report Desktop acceptance:
- P1-1: Native data readiness (byte-identical cache.abf carry-over, multi-table
        readiness probing, count-only table_operations fallback, diagnostics).
- P1-2: Canvas calibration (colored/tinted, dark-theme, and tall/pillarboxed
        pages, plus explicit top-banner occlusion refusal).
- P1-3: Microsoft 'bool' property encoding in the metadata compiler gate.
- P1-4: Per-operation repair isolation in compile.partition_plan & coordinator.
- P2-1: Recursive lexical analysis for nested Power Query M `let ... in ...`.
- P2-2: Schema-valid PBIR `visualGroup` containers & `parentGroupName` coords.
"""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

from vqs.pipeline import _overlap
from vqs.powerbi.measure import measure_report
from vqs.visual.canvas import CanvasUnproven, crop_canvas, locate_desktop_canvas, verify_canvas_scale

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + tag + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))


def _write_rgb_png(path: Path, width: int, height: int,
                   rows: list[bytearray]) -> Path:
    data = bytearray()
    for row in rows:
        data.append(0)
        data.extend(row)
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", head)
        + _png_chunk(b"IDAT", zlib.compress(bytes(data), 6))
        + _png_chunk(b"IEND", b""))
    return path


def _attested() -> dict:
    return {
        "status": "pass", "policy": "microsoft", "mutation_engine": "vqs_typed",
        "validation_provider": "microsoft", "assurance": "microsoft_structural_only",
        "skill": {"snapshot": {"sha256": "a" * 64}},
        "probe": {"path": "/approved/cli", "version": "0.5.0", "available": True},
        "cli": {"status": "pass", "path": "/approved/cli", "version": "0.5.0"},
    }


def _slicer_report(tmp_path: Path, *, show_val: object = "true") -> Path:
    root = tmp_path / "Slicer.Report"
    definition = root / "definition"
    (definition / "pages" / "P1" / "visuals" / "s1").mkdir(parents=True)
    (definition / "pages" / "P1" / "visuals" / "c1").mkdir(parents=True)
    (definition / "version.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0",
    }), encoding="utf-8")
    (definition / "report.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json",
        "themeCollection": {},
    }), encoding="utf-8")
    (definition / "pages" / "pages.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.1.0/schema.json",
        "pageOrder": ["P1"],
    }), encoding="utf-8")
    (definition / "pages" / "P1" / "page.json").write_text(json.dumps({
        "name": "P1", "displayName": "Overview", "width": 1280, "height": 720,
    }), encoding="utf-8")
    (definition / "pages" / "P1" / "visuals" / "s1" / "visual.json").write_text(
        json.dumps({
            "name": "s1",
            "position": {"x": 32, "y": 32, "width": 200, "height": 64, "z": 1000},
            "visual": {
                "visualType": "slicer",
                "visualContainerObjects": {
                    "title": [{"properties": {
                        "show": {"expr": {"Literal": {"Value": show_val}}},
                    }}],
                },
            },
        }),
        encoding="utf-8",
    )
    (definition / "pages" / "P1" / "visuals" / "c1" / "visual.json").write_text(
        json.dumps({
            "name": "c1",
            "position": {"x": 32, "y": 120, "width": 400, "height": 260, "z": 1000},
            "visual": {
                "visualType": "clusteredBarChart",
                "objects": {
                    "categoryAxis": [{"properties": {
                        "labelPrecision": {"expr": {"Literal": {"Value": "2"}}},
                    }}],
                },
            },
        }),
        encoding="utf-8",
    )
    return root


# ---------------------------------------------------------------------------
# P1-1: Native data readiness & cache.abf carry-over
# ---------------------------------------------------------------------------











# ---------------------------------------------------------------------------
# P1-2: Canvas calibration (colored, dark-theme, pillarboxed, banner-blocked)
# ---------------------------------------------------------------------------

def _framed_scene(
    path: Path, *,
    width: int = 1200, height: int = 800,
    page_w: int = 960, page_h: int = 667,
    outspace: tuple[int, int, int] = (255, 255, 255),
    page_bg: tuple[int, int, int] = (240, 245, 246),
    seam_rgb: tuple[int, int, int] = (179, 176, 173),
    pane_bg: tuple[int, int, int] = (255, 255, 255),
    shadow: bool = True,
    banner_height: int = 0,
    pillarboxed: bool = False,
    include_seam: bool = True,
    edit_rows=None,
) -> Path:
    seam_x = page_w if not pillarboxed else width - 180
    rows: list[bytearray] = []
    if not pillarboxed:
        top_margin = (height - page_h) // 2
        bot_edge = top_margin + page_h
        for y in range(height):
            row = bytearray(list(outspace) * width)
            if top_margin <= y < bot_edge:
                for x in range(seam_x):
                    row[3 * x:3 * x + 3] = bytes(page_bg)
                if y == top_margin + 80:
                    for x in range(40, 220):
                        row[3 * x:3 * x + 3] = bytes([27, 48, 60])
            elif shadow and bot_edge <= y < min(height, bot_edge + 12):
                d = y - bot_edge
                v = min(255, 228 + d * 2)
                for x in range(seam_x):
                    row[3 * x:3 * x + 3] = bytes([v, v, v])
            if include_seam:
                for x in range(seam_x, width):
                    rgb = seam_rgb if x in (seam_x, seam_x + 1) else pane_bg
                    row[3 * x:3 * x + 3] = bytes(rgb)
            if y < banner_height:
                for x in range(width):
                    row[3 * x:3 * x + 3] = bytes([253, 246, 243])
            rows.append(row)
    else:
        left_margin = (seam_x - page_w) // 2
        right_edge = left_margin + page_w
        for y in range(height):
            row = bytearray(list(outspace) * width)
            for x in range(left_margin, right_edge):
                row[3 * x:3 * x + 3] = bytes(page_bg)
            if y == 120:
                for x in range(left_margin + 30, left_margin + 180):
                    row[3 * x:3 * x + 3] = bytes([16, 185, 129])
            if include_seam:
                for x in range(seam_x, width):
                    rgb = seam_rgb if x in (seam_x, seam_x + 1) else pane_bg
                    row[3 * x:3 * x + 3] = bytes(rgb)
            if y < banner_height:
                for x in range(width):
                    row[3 * x:3 * x + 3] = bytes([253, 246, 243])
            rows.append(row)
    if edit_rows is not None:
        edit_rows(rows)
    return _write_rgb_png(path, width, height, rows)


def test_p1_2_colored_letterboxed_mfg_canvas_calibrated(tmp_path: Path) -> None:
    """Manufacturing-style tinted #F0F5F6 1440x1000 page with drop shadow."""
    src = _framed_scene(tmp_path / "mfg_clean.png", width=1200, height=800,
                        page_w=960, page_h=667, shadow=True)
    frame = locate_desktop_canvas(src, (1440, 1000))
    assert frame["method"] == "desktop-framed-canvas-boundary-v1"
    assert frame["frame_orientation"] == "letterboxed"
    assert frame["crop"] == [0, 66, 960, 667]
    assert frame["host_divider_x"] == 960
    cropped = tmp_path / "canvas.png"
    proof = crop_canvas(src, cropped, frame)
    assert proof["canvas_pixels"] == [960, 667]


def test_p1_2_dark_theme_canvas_calibrated(tmp_path: Path) -> None:
    """Dark-theme canvas on dark Desktop outspace + dark sidebar hairline."""
    src = _framed_scene(
        tmp_path / "dark.png", width=1100, height=700,
        page_w=896, page_h=504,
        outspace=(30, 34, 42), page_bg=(15, 23, 42),
        seam_rgb=(82, 92, 108), pane_bg=(24, 28, 36), shadow=False,
    )
    frame = locate_desktop_canvas(src, (1280, 720))
    assert frame["method"] == "desktop-framed-canvas-boundary-v1"
    assert frame["crop"] == [0, 98, 896, 504]


def test_p1_2_pillarboxed_framed_canvas_calibrated(tmp_path: Path) -> None:
    """Tall page fitted vertically inside wide viewport (pillarboxed)."""
    src = _framed_scene(
        tmp_path / "tall.png", width=1200, height=720,
        page_w=600, page_h=720, pillarboxed=True, shadow=False,
    )
    frame = locate_desktop_canvas(src, (1000, 1200))
    assert frame["method"] == "desktop-framed-canvas-boundary-v1"
    assert frame["frame_orientation"] == "pillarboxed"
    assert frame["crop"] == [210, 0, 600, 720]


def test_p1_2_top_notification_banner_fails_closed(tmp_path: Path) -> None:
    """Negative control: full-width Desktop notification banner MUST block."""
    src = _framed_scene(tmp_path / "banner.png", width=1200, height=800,
                        page_w=960, page_h=667, banner_height=100)
    with pytest.raises(CanvasUnproven, match="banner occludes"):
        locate_desktop_canvas(src, (1440, 1000))


def _shade_top(n: int, factor: float, fill=None):
    """Row editor for _framed_scene: shade (or fill) the first ``n`` rows, as Desktop's ribbon does."""
    def edit(rows: list[bytearray]) -> None:
        for y in range(n):
            rows[y] = bytearray(bytes(fill) * (len(rows[y]) // 3) if fill
                                else bytes(int(v * factor) for v in rows[y]))
    return edit


def test_p1_2_ribbon_shadow_on_top_rows_is_not_a_banner(tmp_path: Path) -> None:
    """Desktop 2.159 darkens the top ~6 rows uniformly; the divider stays visible."""
    src = _framed_scene(
        tmp_path / "dark_shade.png", width=1100, height=700,
        page_w=896, page_h=504,
        outspace=(30, 34, 42), page_bg=(15, 23, 42),
        seam_rgb=(171, 180, 192), pane_bg=(52, 68, 55), shadow=False, edit_rows=_shade_top(13, 0.94),
    )
    frame = locate_desktop_canvas(src, (1280, 720))
    assert frame["crop"] == [0, 98, 896, 504] and frame["host_divider_x"] == 896


def test_p1_2_ribbon_shadow_over_white_outspace_still_calibrates(tmp_path: Path) -> None:
    """Manufacturing-style light page: shaded top rows (255 -> ~237) are not the outspace."""
    src = _framed_scene(tmp_path / "mfg_shade.png", width=1200, height=800,
                        page_w=960, page_h=667, shadow=True,
                        edit_rows=_shade_top(13, 0.93))
    frame = locate_desktop_canvas(src, (1440, 1000))
    assert frame["crop"] == [0, 66, 960, 667]


def test_p1_2_stray_outspace_coloured_row_without_top_outspace_is_refused(tmp_path: Path) -> None:
    """Negative control: the page reaches the top; one white row at y=8 must not pose as outspace."""
    def no_top_outspace(rows: list[bytearray]) -> None:
        for y in range(66):
            rows[y][:960 * 3] = bytes((255, 255, 255) if y == 8 else (240, 245, 246)) * 960

    src = _framed_scene(tmp_path / "no_top_out.png", width=1200, height=800,
                        page_w=960, page_h=667, shadow=False, edit_rows=no_top_outspace)
    try:
        frame = locate_desktop_canvas(src, (1440, 1000))
    except ValueError:
        return
    assert frame["crop"][1] not in range(4, 24)


def test_p1_2_banner_matching_the_divider_colour_still_blocks(tmp_path: Path) -> None:
    """Negative control: a full-width banner in the divider's own grey hides it."""
    src = _framed_scene(
        tmp_path / "grey_banner.png", width=1100, height=700,
        page_w=896, page_h=504,
        outspace=(30, 34, 42), page_bg=(15, 23, 42),
        seam_rgb=(171, 180, 192), pane_bg=(52, 68, 55), shadow=False,
        edit_rows=_shade_top(40, 1.0, fill=(171, 180, 192)),
    )
    with pytest.raises(CanvasUnproven, match="banner occludes"):
        locate_desktop_canvas(src, (1280, 720))


def test_p1_2_framed_without_sidebar_or_wrong_aspect_blocks(tmp_path: Path) -> None:
    no_seam = _framed_scene(tmp_path / "no_seam.png", include_seam=False)
    with pytest.raises(CanvasUnproven):
        locate_desktop_canvas(no_seam, (1440, 1000))
    wrong_aspect = _framed_scene(tmp_path / "wrong.png", page_w=960, page_h=667)
    with pytest.raises(CanvasUnproven):
        locate_desktop_canvas(wrong_aspect, (1280, 720))


# ---------------------------------------------------------------------------
# P1-3: Microsoft 'bool' property encoding
# ---------------------------------------------------------------------------

def _bool_metadata(_att, capability: str, *args):
    if capability == "catalog.describe":
        return {"status": "pass", "sha256": "b" * 64,
                "data": {"deprecated": False, "requiredRoles": []}}
    if len(args) >= 3 and args[1] == "title" and args[2] == "show":
        return {"status": "pass", "sha256": "c" * 64,
                "data": {"property": {"type": "bool"}}}
    return {"status": "pass", "sha256": "d" * 64,
            "data": {"property": {"type": "formatting"}}}






# ---------------------------------------------------------------------------
# P1-4: Per-operation repair isolation
# ---------------------------------------------------------------------------





# ---------------------------------------------------------------------------
# P2-1: Nested Power Query `let` static analysis
# ---------------------------------------------------------------------------





# ---------------------------------------------------------------------------
# P2-2: PBIR visualGroup containers & parentGroupName coordinate resolution
# ---------------------------------------------------------------------------

def _grouped_report(
    tmp_path: Path, *,
    group_doc: dict,
    child_pos: dict | None = None,
    child_parent: str | None = "grp1",
) -> Path:
    root = tmp_path / "Grouped.Report"
    definition = root / "definition"
    for vid in ("hdr", "grp1", "c1", "c2"):
        (definition / "pages" / "P1" / "visuals" / vid).mkdir(parents=True)
    (definition / "version.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0",
    }), encoding="utf-8")
    (definition / "report.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json",
        "themeCollection": {},
    }), encoding="utf-8")
    (definition / "pages" / "pages.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.1.0/schema.json",
        "pageOrder": ["P1"],
    }), encoding="utf-8")
    (definition / "pages" / "P1" / "page.json").write_text(json.dumps({
        "name": "P1", "displayName": "Grouped", "width": 1280, "height": 720,
    }), encoding="utf-8")
    (definition / "pages" / "P1" / "visuals" / "hdr" / "visual.json").write_text(
        json.dumps({
            "name": "hdr",
            "position": {"x": 32, "y": 32, "width": 1200, "height": 60, "z": 100},
            "visual": {"visualType": "textbox"},
        }), encoding="utf-8",
    )
    (definition / "pages" / "P1" / "visuals" / "grp1" / "visual.json").write_text(
        json.dumps(group_doc), encoding="utf-8",
    )
    c1_doc: dict = {
        "name": "c1",
        "position": child_pos or {"x": 0, "y": 0, "width": 580, "height": 240, "z": 1000},
        "visual": {"visualType": "clusteredBarChart"},
    }
    if child_parent is not None:
        c1_doc["parentGroupName"] = child_parent
    (definition / "pages" / "P1" / "visuals" / "c1" / "visual.json").write_text(
        json.dumps(c1_doc), encoding="utf-8",
    )
    (definition / "pages" / "P1" / "visuals" / "c2" / "visual.json").write_text(
        json.dumps({
            "name": "c2",
            "parentGroupName": "grp1",
            "position": {"x": 600, "y": 0, "width": 580, "height": 240, "z": 1000},
            "visual": {"visualType": "lineChart"},
        }), encoding="utf-8",
    )
    return root




def test_p2_2_real_overlap_of_grouped_child_is_still_detected(tmp_path: Path) -> None:
    # Group sits at y=50, so child c1 at relative y=0 lands at canvas y=50,
    # genuinely overlapping hdr at y=32..92!
    report = _grouped_report(
        tmp_path,
        group_doc={
            "name": "grp1",
            "position": {"x": 32, "y": 50, "width": 1180, "height": 240, "z": 1000},
            "visualGroup": {"displayName": "Overlapping", "groupMode": "ScaleMode"},
        },
    )
    measured = measure_report(str(report))
    ov = _overlap(measured["rules"]["layout.no_visual_overlap"])
    assert ov["status"] == "fail"
    pairs = {tuple(sorted(c["visuals"])) for c in ov["evidence"]["conflicts"]}
    assert ("c1", "hdr") in pairs






# ---------------------------------------------------------------------------
# S41-01: Independent review corrective regressions (readiness + cache seal)
# ---------------------------------------------------------------------------







# ---------------------------------------------------------------------------
# S41-02 & S41-03: End-to-end canvas -> bundle -> regions -> verify pipelines
# ---------------------------------------------------------------------------



def _single_page_report(
    tmp_path: Path, canvas: tuple[int, int], visuals: dict[str, dict],
) -> Path:
    root = tmp_path / "Rep.Report"
    definition = root / "definition"
    (definition / "pages" / "P1" / "visuals").mkdir(parents=True)
    (definition / "version.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0",
    }), encoding="utf-8")
    (definition / "report.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json",
        "themeCollection": {},
    }), encoding="utf-8")
    (definition / "pages" / "pages.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.1.0/schema.json",
        "pageOrder": ["P1"],
    }), encoding="utf-8")
    (definition / "pages" / "P1" / "page.json").write_text(json.dumps({
        "name": "P1", "displayName": "P1", "width": canvas[0], "height": canvas[1],
    }), encoding="utf-8")
    for vid, doc in visuals.items():
        vdir = definition / "pages" / "P1" / "visuals" / vid
        vdir.mkdir(parents=True)
        (vdir / "visual.json").write_text(json.dumps(doc), encoding="utf-8")
    return root




def test_s41_02_nonuniform_aspect_distortion_rejected() -> None:
    with pytest.raises(CanvasUnproven, match="aspect/scale mismatch"):
        verify_canvas_scale(960, 664, 1440, 1000)






# ---------------------------------------------------------------------------
# Second independent review (#6195048187) residual regressions: S41-01 & S41-02
# ---------------------------------------------------------------------------











# ---------------------------------------------------------------------------
# Third independent review (#6195928786) S41-01 inventory reconciliation
# ---------------------------------------------------------------------------








def _dark_scene_with(path: Path, *spans: tuple[int, int, tuple[int, int, int]]) -> Path:
    """Dark 896x504 framed page (top edge y=98) with full-width content rows."""
    def edit(rows):
        for start, stop, colour in spans:
            for y in range(start, stop):
                for x in range(int(896 * 0.95)):
                    rows[y][3 * x:3 * x + 3] = bytes(colour)
    return _framed_scene(path, width=1100, height=700, page_w=896, page_h=504,
                         outspace=(30, 34, 42), page_bg=(15, 23, 42), seam_rgb=(82, 92, 108),
                         pane_bg=(24, 28, 36), shadow=False, edit_rows=edit)


def test_content_stepping_harder_than_the_frame_edge_still_locates(tmp_path: Path) -> None:
    """Hosted 2.160: a slicer just under the page top out-stepped the frame edge."""
    frame = locate_desktop_canvas(_dark_scene_with(tmp_path / "band.png", (108, 138, (120, 120, 60))),
                                  (1280, 720))
    assert frame["crop"] == [0, 98, 896, 504]
    assert frame["edge_selection"] == "unique_crisp_step_pair"


def test_two_fitting_edge_pairs_fail_closed(tmp_path: Path) -> None:
    src = _dark_scene_with(tmp_path / "hair.png", (99, 100, (150, 150, 150)), (599, 600, (150, 150, 150)))
    with pytest.raises(CanvasUnproven, match="ambiguous framed page edges"):
        locate_desktop_canvas(src, (1280, 720))


def test_second_fitting_pair_blocks_even_when_the_strongest_pair_fits(monkeypatch) -> None:
    """Review R3 on #215 (exact probe): rows 90..413 differ from outspace;
    (90, 410) and (94, 414) both fit a 400x320 canvas with symmetric
    outspace. The strongest pair fitting is not proof: fail closed."""
    from vqs.visual import canvas as canvas_mod

    def level(y):
        return 180 if 90 <= y < 94 else 40 if 94 <= y < 410 else 60 if 410 <= y < 414 else 200
    raw = b"".join(bytes([level(y)]) * (500 * 3) for y in range(500))
    monkeypatch.setattr(canvas_mod, "_find_host_divider", lambda *a: (400, (120, 120, 120), False))
    with pytest.raises(CanvasUnproven, match="ambiguous framed page edges"):
        canvas_mod._locate_framed_canvas(raw, 500, 500, 3, (400, 320), "a" * 64)


@pytest.mark.parametrize("bands,expected", [(True, None), (False, [74, 0, 320, 400])])
def test_pillarboxed_second_fitting_pair_blocks(monkeypatch, bands, expected) -> None:
    """Re-review F4 on #215: the pillarboxed branch evaluates every crisp
    column step like the letterboxed one. (70, 390) and (74, 394) both fit
    a 320x400 canvas with symmetric outspace: fail closed. Without the
    4 px bands the single pair still locates (positive control)."""
    from vqs.visual import canvas as canvas_mod

    def level(x):
        if bands and (70 <= x < 74 or 390 <= x < 394):
            return 180 if x < 74 else 60
        return 40 if 74 <= x < 394 else 200
    row = b"".join(bytes([level(x)]) * 3 for x in range(500))
    raw = row * 400
    monkeypatch.setattr(canvas_mod, "_find_host_divider", lambda *a: (460, (120, 120, 120), False))
    if expected is None:
        with pytest.raises(CanvasUnproven, match="ambiguous framed page edges"):
            canvas_mod._locate_framed_canvas(raw, 500, 400, 3, (320, 400), "a" * 64)
    else:
        found = canvas_mod._locate_framed_canvas(raw, 500, 400, 3, (320, 400), "a" * 64)
        assert found["crop"] == expected and found["frame_orientation"] == "pillarboxed"
