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

import hashlib
import json
import os
import struct
import zlib
from pathlib import Path

import pytest

from tests.test_s16_candidate_model import _project as _s16_project
from vqs.capture import (
    _bound_report_scope,
    _bound_report_tables,
    _call_readiness,
    _validated_readiness,
)
from vqs.pbir import (
    read_report_files,
    report_context,
    resolve_visual_position,
)
from vqs.pipeline import _overlap, _within_page, repair_candidate
from vqs.powerbi.author import compile as gate
from vqs.powerbi.cycles import ModelingError, check_model, m_edges, within_let_cycles
from vqs.powerbi.measure import measure_report
from vqs.powerbi.modeling import (
    ModelingError as LiveModelingError,
)
from vqs.powerbi.modeling import (
    ModelingScope,
    StdioModelingClient,
)
from vqs.repair.execute import RepairError, stage_candidate_workspace
from vqs.review import bundle as review_bundle
from vqs.visual.canvas import (
    CanvasUnproven,
    crop_canvas,
    extract_report_canvases,
    locate_desktop_canvas,
    verify_canvas_scale,
)
from vqs.visual.composition import composition_facts
from vqs.visual.regions import RegionError, build_regions, verify_regions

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

def test_p1_1_byte_identical_staging_carries_physical_cache_abf(tmp_path: Path) -> None:
    original, model = _s16_project(tmp_path / "src", "table T\n")
    cache_bytes = b"synthetic-populated-vertipaq-cache-payload"
    (model / ".pbi" / "cache.abf").write_bytes(cache_bytes)
    cand = tmp_path / "work" / "candidate.Report"

    ws = stage_candidate_workspace(str(original), str(cand))
    staged_model = Path(ws["model_copy"])
    assert (staged_model / ".pbi" / "cache.abf").read_bytes() == cache_bytes
    # Ephemeral settings under .pbi/cache/ must still never be imported.
    assert not (staged_model / ".pbi" / "cache" / "localSettings.json").exists()
    assert ws["cache_abf"]["copied"] is True
    assert ws["cache_abf"]["sha256"] == hashlib.sha256(cache_bytes).hexdigest()
    assert ws["cache_abf"]["model_digest"] == ws["model_digest"]


def test_p1_1_empty_cache_abf_not_copied(tmp_path: Path) -> None:
    original, model = _s16_project(tmp_path / "src", "table T\n")
    (model / ".pbi" / "cache.abf").write_bytes(b"")
    cand = tmp_path / "work" / "candidate.Report"

    ws = stage_candidate_workspace(str(original), str(cand))
    staged_model = Path(ws["model_copy"])
    assert not (staged_model / ".pbi" / "cache.abf").exists()
    assert ws["cache_abf"]["copied"] is False
    assert ws["cache_abf"]["reason"] == "empty_cache_abf"


def test_p1_1_symlinked_cache_abf_refused(tmp_path: Path) -> None:
    original, model = _s16_project(tmp_path / "src", "table T\n")
    outside = tmp_path / "outside.abf"
    outside.write_bytes(b"secret-outside-bytes")
    link = model / ".pbi" / "cache.abf"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("symlinks require elevated privileges on this Windows host")
    cand = tmp_path / "work" / "candidate.Report"
    with pytest.raises(RepairError, match="unsafe .pbi/cache.abf"):
        stage_candidate_workspace(str(original), str(cand))
    assert not (tmp_path / "work" / "Model.SemanticModel").exists()


def test_p1_1_readiness_probes_past_empty_table_and_lists_tables_when_count_only() -> None:
    client = StdioModelingClient(target_pid=555)
    client._model = "localhost:60000/TestModel"

    def vendor(tool: str, req: dict) -> dict:
        op = req["operation"]
        if tool == "model_operations" and op == "GetStats":
            return {"operation": op, "data": {"TableCount": 2}}
        if tool == "table_operations" and op == "List":
            return {"operation": op, "data": [{"name": "_Measures"}, {"name": "Fact Sales"}]}
        if tool == "dax_query_operations" and op == "Execute":
            if "_Measures" in req["query"]:
                return {"operation": op, "data": {"rows": [{"[n]": 0}]}}
            return {"operation": op, "data": {"rows": [{"[n]": 216}]}}
        raise AssertionError((tool, req))

    client._call = vendor  # type: ignore[method-assign]
    ready = client.readiness(ModelingScope(source_sha256="a" * 64))
    assert ready["populated"] is True
    assert ready["probe_table"] == "Fact Sales"
    assert ready["data_rows"] == 216


def test_p1_1_all_empty_tables_fail_closed_with_diagnostic_detail() -> None:
    client = StdioModelingClient(target_pid=555)
    client._model = "localhost:60000/TestModel"

    def vendor(tool: str, req: dict) -> dict:
        op = req["operation"]
        if op == "GetStats":
            return {"operation": op, "data": {"Tables": [{"name": "Line"}, {"name": "Production"}]}}
        if op == "Execute":
            return {"operation": op, "data": {"rows": [{"[n]": 0}]}}
        raise AssertionError((tool, req))

    client._call = vendor  # type: ignore[method-assign]
    ready = client.readiness(ModelingScope(source_sha256="a" * 64))
    assert ready["populated"] is False
    assert "refresh" in ready["detail"].lower()
    with pytest.raises(OSError, match="Data not populated or readiness flag invalid:.*refresh"):
        _validated_readiness(ready, requested_scope=ModelingScope(source_sha256="a" * 64))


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


def test_p1_3_bool_property_encoding_passes_canonical_literals(
    tmp_path: Path, monkeypatch,
) -> None:
    report = _slicer_report(tmp_path, show_val="true")
    monkeypatch.setattr(gate.metadata, "query", _bool_metadata)
    plan = {"operations": [{
        "type": "theme.set",
        "selector": {"page": "P1", "visual": "s1"},
        "target": "visual",
        "path": ["visual", "visualContainerObjects", "title", 0,
                 "properties", "show", "expr", "Literal", "Value"],
        "old": "true", "value": "false",
        "writes": ["definition/pages/P1/visuals/s1/visual.json"],
    }]}
    receipt = gate.evaluate(plan, str(report), _attested())
    assert receipt["status"] == "pass", receipt
    assert receipt["operations"][0]["property"] == "title.show"
    assert receipt["operations"][0]["old"] == "true"
    assert receipt["operations"][0]["new"] == "false"


@pytest.mark.parametrize("bad_val", ["True", "False", "1", "yes", False])
def test_p1_3_bool_property_rejects_noncanonical_values(
    tmp_path: Path, monkeypatch, bad_val: object,
) -> None:
    report = _slicer_report(tmp_path, show_val="true")
    monkeypatch.setattr(gate.metadata, "query", _bool_metadata)
    plan = {"operations": [{
        "type": "theme.set",
        "selector": {"page": "P1", "visual": "s1"},
        "target": "visual",
        "path": ["visual", "visualContainerObjects", "title", 0,
                 "properties", "show", "expr", "Literal", "Value"],
        "old": "true", "value": bad_val,
        "writes": ["definition/pages/P1/visuals/s1/visual.json"],
    }]}
    receipt = gate.evaluate(plan, str(report), _attested())
    assert receipt["status"] == "blocked", (bad_val, receipt)


# ---------------------------------------------------------------------------
# P1-4: Per-operation repair isolation
# ---------------------------------------------------------------------------

def test_p1_4_partition_plan_isolates_unsupported_op_and_keeps_geometry(
    tmp_path: Path, monkeypatch,
) -> None:
    report = _slicer_report(tmp_path, show_val="true")
    monkeypatch.setattr(gate.metadata, "query", _bool_metadata)
    # c1 categoryAxis.labelPrecision returns type="formatting" (unsupported for
    # precision!), while spacing.adjust on c1 position.x is valid & independent.
    mixed_plan = {
        "schema_version": "vqs.plan/1",
        "operations": [
            {
                "type": "axis.tick_format",
                "selector": {"page": "P1", "visual": "c1"},
                "target": "visual",
                "path": ["visual", "objects", "categoryAxis", 0,
                         "properties", "labelPrecision", "expr", "Literal", "Value"],
                "old": "2", "value": "3",
                "writes": ["definition/pages/P1/visuals/c1/visual.json"],
            },
            {
                "type": "spacing.adjust",
                "selector": {"page": "P1", "visual": "c1"},
                "target": "visual",
                "path": ["position", "x"],
                "old": 32, "value": 40,
                "writes": ["definition/pages/P1/visuals/c1/visual.json"],
            },
        ],
        "write_targets": ["definition/pages/P1/visuals/c1/visual.json"],
        "affected_pages": ["P1"],
    }
    # Direct evaluate() MUST remain strictly fail-closed.
    direct = gate.evaluate(mixed_plan, str(report), _attested())
    assert direct["status"] == "blocked"

    # partition_plan() isolates the blocked formatting op and preserves geometry.
    part = gate.partition_plan(mixed_plan, str(report), _attested())
    assert part["status"] == "partial"
    assert len(part["held_operations"]) == 1
    assert part["held_operations"][0]["type"] == "axis.tick_format"
    assert part["held_operations"][0]["decision"] == "held_unsupported_operation"
    assert "not proven" in part["held_operations"][0]["reason"]
    exec_plan = part["executable_plan"]
    assert len(exec_plan["operations"]) == 1
    assert exec_plan["operations"][0]["type"] == "spacing.adjust"
    # And the partitioned executable_plan passes direct evaluate() cleanly!
    assert gate.evaluate(exec_plan, str(report), _attested())["status"] == "pass"


def test_p1_4_partition_plan_all_blocked_returns_none_executable(
    tmp_path: Path, monkeypatch,
) -> None:
    report = _slicer_report(tmp_path, show_val="true")
    monkeypatch.setattr(gate.metadata, "query", _bool_metadata)
    plan = {"operations": [{
        "type": "axis.tick_format",
        "selector": {"page": "P1", "visual": "c1"},
        "target": "visual",
        "path": ["visual", "objects", "categoryAxis", 0,
                 "properties", "labelPrecision", "expr", "Literal", "Value"],
        "old": "2", "value": "3",
        "writes": ["definition/pages/P1/visuals/c1/visual.json"],
    }]}
    part = gate.partition_plan(plan, str(report), _attested())
    assert part["status"] == "blocked"
    assert part["executable_plan"] is None
    assert len(part["held_operations"]) == 1


# ---------------------------------------------------------------------------
# P2-1: Nested Power Query `let` static analysis
# ---------------------------------------------------------------------------

def test_p2_1_contoso_style_nested_let_in_transform_is_acyclic(tmp_path: Path) -> None:
    model = tmp_path / "M.SemanticModel"
    (model / "tables").mkdir(parents=True)
    tmdl = (
        "table FactSales\n"
        "\tpartition FactSales = m\n"
        "\t\tmode: import\n"
        "\t\tsource =\n"
        "\t\t\tlet\n"
        "\t\t\t\tMonths = {1..12},\n"
        "\t\t\t\tRows = List.Transform(Months, (m as number) =>\n"
        "\t\t\t\t\tlet\n"
        "\t\t\t\t\t\tQty = m * 2,\n"
        "\t\t\t\t\t\tAmt = Qty * 10\n"
        "\t\t\t\t\tin\n"
        "\t\t\t\t\t\t[Month = m, Amount = Amt]\n"
        "\t\t\t\t),\n"
        "\t\t\t\tSource = Table.FromRecords(Rows)\n"
        "\t\t\tin\n"
        "\t\t\t\tSource\n"
    )
    (model / "tables" / "FactSales.tmdl").write_text(tmdl, encoding="utf-8")
    report = check_model(str(model))
    assert report["acyclic"] is True
    assert report["let_cycles"] == []
    assert report["m_cycles"] == []


def test_p2_1_nested_let_cycle_detection_and_shadowing() -> None:
    # Free reference to outer sibling inside nested let forms a real cycle.
    outer_cycle = within_let_cycles("let a = (let x = b in x), b = a in a")
    assert {frozenset(c) for c in outer_cycle} == {frozenset({"a", "b"})}
    # Inner shadowing of `b` breaks the outer dependency -> acyclic.
    assert within_let_cycles("let a = (let b = 1 in b), b = a in a") == []
    # Cycle strictly inside inner nested let is still detected.
    inner_cycle = within_let_cycles("let a = (let x = y, y = x in x), b = 1 in b")
    assert {frozenset(c) for c in inner_cycle} == {frozenset({"x", "y"})}
    # Truncated nested let missing `in` still fails closed.
    with pytest.raises(ModelingError):
        m_edges({"Q": "let a = (let b = 1) in a"})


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


@pytest.mark.parametrize("mode", ["ScaleMode", "ScrollMode"])
def test_p2_2_valid_visual_group_parses_and_resolves_child_positions(
    tmp_path: Path, mode: str,
) -> None:
    report = _grouped_report(
        tmp_path,
        group_doc={
            "name": "grp1",
            "position": {"x": 32, "y": 200, "width": 1180, "height": 240, "z": 1000},
            "visualGroup": {"displayName": "Charts", "groupMode": mode},
        },
    )
    found = read_report_files(report)
    assert found["issues"] == []
    ctx = report_context(report)
    group_entries = [v for v in ctx["pages"][0]["visuals"] if v["visual_id"] == "grp1"]
    assert len(group_entries) == 1
    assert group_entries[0]["container_kind"] == "visualGroup"
    assert group_entries[0]["group_mode"] == mode

    measured = measure_report(str(report))
    non_model_issues = [
        i for i in measured["coverage"]["issues"]
        if i.get("rule") != "model_reference_absent"
    ]
    assert non_model_issues == []
    ov = _overlap(measured["rules"]["layout.no_visual_overlap"])
    wp = _within_page(measured["rules"]["layout.visuals_within_page"])
    assert ov["status"] == "pass", ov
    assert wp["status"] == "pass", wp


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


@pytest.mark.parametrize("bad_group,expected_rule", [
    (
        {"name": "grp1", "position": {"x": 0, "y": 0, "width": 100, "height": 100},
         "visualGroup": {"displayName": "Bad", "groupMode": "UnknownMode"}},
        "visual_doc_unreadable",
    ),
    (
        {"name": "grp1", "position": {"x": 0, "y": 0, "width": 100, "height": 100},
         "visual": {"visualType": "card"},
         "visualGroup": {"displayName": "Both", "groupMode": "ScaleMode"}},
        "visual_doc_unreadable",
    ),
    (
        {"name": "grp1", "position": {"x": 0, "y": 0, "width": 100, "height": 100}},
        "visual_metadata_incomplete",
    ),
])
def test_p2_2_malformed_visual_group_fails_closed(
    tmp_path: Path, bad_group: dict, expected_rule: str,
) -> None:
    report = _grouped_report(tmp_path, group_doc=bad_group)
    found = read_report_files(report)
    assert any(i["rule"] == expected_rule and i.get("visual") == "grp1"
               for i in found["issues"]), found["issues"]
    with pytest.raises(ValueError, match="Report metadata invalid"):
        report_context(report)


def test_p2_2_cyclic_or_dangling_parent_group_fails_closed() -> None:
    cyclic = {
        "g1": {"name": "g1", "parentGroupName": "g2",
               "position": {"x": 10, "y": 10, "width": 100, "height": 100},
               "visualGroup": {"groupMode": "ScaleMode"}},
        "g2": {"name": "g2", "parentGroupName": "g1",
               "position": {"x": 10, "y": 10, "width": 100, "height": 100},
               "visualGroup": {"groupMode": "ScaleMode"}},
    }
    rect, err = resolve_visual_position(cyclic, "g1")
    assert rect is None and err == "parent_group_cycle"
    dangling = {
        "c1": {"name": "c1", "parentGroupName": "missing",
               "position": {"x": 0, "y": 0, "width": 100, "height": 100},
               "visual": {"visualType": "card"}},
    }
    rect2, err2 = resolve_visual_position(dangling, "c1")
    assert rect2 is None and err2 == "parent_group_missing"


# ---------------------------------------------------------------------------
# S41-01: Independent review corrective regressions (readiness + cache seal)
# ---------------------------------------------------------------------------

def test_s41_01_populated_dimension_cannot_conceal_empty_fact_table() -> None:
    """Negative control: Dim Line=6 + Production=0 MUST return populated=False."""
    client = StdioModelingClient(target_pid=555)
    client._model = "localhost:60000/MfgModel"
    probed: list[str] = []

    def vendor(tool: str, req: dict) -> dict:
        op = req["operation"]
        if op == "GetStats":
            return {"operation": op, "data": {"Tables": [
                {"name": "Dim Line", "columnCount": 4},
                {"name": "Production", "columnCount": 11},
            ]}}
        if op == "Execute":
            q = req["query"]
            probed.append(q)
            if "Dim Line" in q:
                return {"operation": op, "data": {"rows": [{"[n]": 6}]}}
            if "Production" in q:
                return {"operation": op, "data": {"rows": [{"[n]": 0}]}}
        raise AssertionError((tool, req))

    client._call = vendor  # type: ignore[method-assign]
    ready = client.readiness(ModelingScope(source_sha256="a" * 64))
    assert ready["populated"] is False
    assert "Production" in ready["empty_tables"]
    assert ready["table_counts"] == {"Dim Line": 6, "Production": 0}
    assert any("Production" in q for q in probed)


def test_s41_01_populated_dimension_and_fact_passes_and_required_tables_enforced() -> None:
    """Positive + required-table negative control for S41-01."""
    client = StdioModelingClient(target_pid=555)
    client._model = "localhost:60000/MfgModel"

    def vendor(tool: str, req: dict) -> dict:
        op = req["operation"]
        if op == "GetStats":
            return {"operation": op, "data": {"Tables": [
                {"name": "Dim Line", "columnCount": 4},
                {"name": "Production", "columnCount": 11},
            ]}}
        if op == "Execute":
            q = req["query"]
            n = 6 if "Dim Line" in q else 216
            return {"operation": op, "data": {"rows": [{"[n]": n}]}}
        raise AssertionError((tool, req))

    client._call = vendor  # type: ignore[method-assign]
    ok = client.readiness(
        ModelingScope(source_sha256="a" * 64),
        required_tables=("Dim Line", "Production"),
    )
    assert ok["populated"] is True
    assert ok["table_counts"] == {"Dim Line": 6, "Production": 216}

    missing = client.readiness(
        ModelingScope(source_sha256="a" * 64),
        required_tables=("Dim Line", "MissingFact"),
    )
    assert missing["populated"] is False
    assert "MissingFact" in missing["missing_tables"]


def test_s41_01_cache_abf_provenance_reaches_sealed_repair_and_adopted_workspace(
    tmp_path: Path,
) -> None:
    """End-to-end repair_candidate seals cache_abf provenance and marks untrusted."""
    original, model = _s16_project(tmp_path / "src", "table T\n")
    cache_bytes = b"synthetic-cache-abf-bytes-v041"
    (model / ".pbi" / "cache.abf").write_bytes(cache_bytes)
    expected_sha = hashlib.sha256(cache_bytes).hexdigest()
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps({
        "operations": [{
            "type": "axis.tick_format",
            "target": "visual",
            "selector": {"page": "P1", "visual": "v1"},
            "path": ["visual", "objects", "categoryAxis", 0,
                     "properties", "labelPrecision", "expr", "Literal", "Value"],
            "old": "2", "value": "3",
            "writes": ["definition/pages/P1/visuals/v1/visual.json"],
        }],
        "write_targets": ["definition/pages/P1/visuals/v1/visual.json"],
        "rollback": "re-materialize from original",
    }), encoding="utf-8")
    cand = tmp_path / "work" / "cand.Report"
    res = repair_candidate(
        str(plan_path), str(original), str(cand),
        run_root=str(tmp_path / "runs"), run_id="s41-cache-seal",
        authoring_backend="direct",
    )
    assert res["verdict"] == "pass", res
    repairs = json.loads((Path(res["run_dir"]) / "repairs.json").read_text(encoding="utf-8"))
    cache_rec = repairs["workspace"]["model"]["cache_abf"]
    assert cache_rec["copied"] is True
    assert cache_rec["adopted"] is False
    assert cache_rec["sha256"] == expected_sha
    assert "untrusted_cache_copy" in cache_rec["trust"]

    # Re-staging into an adopted identical-TMDL workspace checks & hashes cache too.
    cand2 = tmp_path / "work" / "cand2.Report"
    adopted_ws = stage_candidate_workspace(str(original), str(cand2))
    assert adopted_ws["adopted"] is True
    assert adopted_ws["cache_abf"]["adopted"] is True
    assert adopted_ws["cache_abf"]["sha256"] == expected_sha
    assert "untrusted_cache_copy" in adopted_ws["cache_abf"]["trust"]


# ---------------------------------------------------------------------------
# S41-02 & S41-03: End-to-end canvas -> bundle -> regions -> verify pipelines
# ---------------------------------------------------------------------------

def _make_manifest_for_bundle(
    report: Path, renders: Path, page_id: str, canvas: tuple[int, int],
) -> None:
    from vqs.pbir import source_digest

    src_sha = source_digest(report)
    raw_png = renders / f"{page_id}.png"
    proof = extract_report_canvases(renders, [page_id], canvas)
    assert proof["status"] == "complete", proof
    page_proof = proof["pages"][page_id]
    manifest = {
        "schema_version": "vqs.capture-manifest/1",
        "source_sha256": src_sha,
        "page_images": {page_id: raw_png.name},
        "files": {raw_png.name: hashlib.sha256(raw_png.read_bytes()).hexdigest()},
        "desktop": {"pid": 1234, "version": "2.140.0"},
        "data_readiness": {
            "populated": True,
            "method": "modeling-mcp:repeat-query",
            "rowcount": 1,
            "data_rows": 42,
            "probe_table": "Fact",
            "query_hash": "b" * 64,
            "scope": {"model": "localhost:60000/Test", "source_sha256": src_sha},
        },
        "calibration": {
            "canvas_width": canvas[0], "canvas_height": canvas[1],
            "scale": 1, "method": "bridge-page-identity",
            "geometry_calibration": "blocked",
            "geometry_reason": "test raw screenshot with verified canvas crop",
        },
        "canvas_review": {
            "status": proof["status"],
            "method": page_proof["method"],
            "proof_file": "canvas-evidence.json",
            "page_images": {page_id: page_proof["canvas_image"]},
            "files": {page_proof["canvas_image"]: page_proof["canvas_sha256"]},
            "pixels": {page_id: page_proof["canvas_pixels"]},
        },
    }
    (renders / "capture-manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")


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


@pytest.mark.parametrize("case,canvas,scene_kw", [
    ("mfg_letterboxed_960x667", (1440, 1000),
     {"width": 1200, "height": 800, "page_w": 960, "page_h": 667, "shadow": True}),
    ("dark_letterboxed_896x504", (1280, 720),
     {"width": 1100, "height": 700, "page_w": 896, "page_h": 504,
      "outspace": (30, 34, 42), "page_bg": (15, 23, 42),
      "seam_rgb": (82, 92, 108), "pane_bg": (24, 28, 36), "shadow": False}),
    ("pillarboxed_600x720", (1000, 1200),
     {"width": 1200, "height": 720, "page_w": 600, "page_h": 720,
      "pillarboxed": True, "shadow": False}),
])
def test_s41_02_end_to_end_canvas_bundle_regions_verify(
    tmp_path: Path, case: str, canvas: tuple[int, int], scene_kw: dict,
) -> None:
    """S41-02: new canvas modes pass extract -> bundle -> build_regions -> verify_regions."""
    report = _single_page_report(tmp_path / case, canvas, {
        "v1": {
            "name": "v1",
            "position": {"x": 60, "y": 80, "width": 300, "height": 180, "z": 100},
            "visual": {"visualType": "card"},
        },
    })
    renders = tmp_path / case / "renders"
    renders.mkdir()
    _framed_scene(renders / "P1.png", **scene_kw)
    _make_manifest_for_bundle(report, renders, "P1", canvas)
    bundle_dir = tmp_path / case / "bundle"
    review_bundle.pack(str(report), str(renders), str(bundle_dir), "fixer-test")
    verified_b = review_bundle.verify(str(bundle_dir), str(report))
    assert verified_b["review_image_basis"] == "verified_canvas"

    regions_dir = tmp_path / case / "regions"
    built = build_regions(str(bundle_dir), str(regions_dir), report=str(report))
    assert len(built["regions"]) == 1
    assert built["regions"][0]["visual_id"] == "v1"
    v_res = verify_regions(str(bundle_dir), str(regions_dir), report=str(report))
    assert v_res["status"] == "verified"


def test_s41_02_nonuniform_aspect_distortion_rejected() -> None:
    with pytest.raises(CanvasUnproven, match="aspect/scale mismatch"):
        verify_canvas_scale(960, 664, 1440, 1000)


def test_s41_03_grouped_and_nested_group_regions_crop_true_canvas_pixels_and_reject_wrong_crop(
    tmp_path: Path,
) -> None:
    """S41-03: grouped & nested-group visuals crop true canvas coords; wrong crop fails."""
    # Exact GPT-6.2 geometry: 640x360 canvas, nested g_outer(100,40) -> g_inner(100,60)
    # -> v1 local(14,20,80,60) => true canvas position (214,120,80,60).
    # Also include a hidden group + hidden child that MUST be excluded.
    report = _single_page_report(tmp_path / "grp", (640, 360), {
        "g_outer": {
            "name": "g_outer",
            "position": {"x": 100, "y": 40, "width": 450, "height": 280, "z": 100},
            "visualGroup": {"displayName": "Outer", "groupMode": "ScaleMode"},
        },
        "g_inner": {
            "name": "g_inner",
            "parentGroupName": "g_outer",
            "position": {"x": 100, "y": 60, "width": 300, "height": 200, "z": 100},
            "visualGroup": {"displayName": "Inner", "groupMode": "ScaleMode"},
        },
        "v1": {
            "name": "v1",
            "parentGroupName": "g_inner",
            "position": {"x": 14, "y": 20, "width": 80, "height": 60, "z": 200},
            "visual": {"visualType": "card"},
        },
        "g_hidden": {
            "name": "g_hidden",
            "isHidden": True,
            "position": {"x": 10, "y": 10, "width": 100, "height": 100, "z": 50},
            "visualGroup": {"displayName": "Hidden", "groupMode": "ScaleMode"},
        },
        "v_hidden_child": {
            "name": "v_hidden_child",
            "parentGroupName": "g_hidden",
            "position": {"x": 5, "y": 5, "width": 50, "height": 40, "z": 60},
            "visual": {"visualType": "card"},
        },
    })
    ctx = report_context(report)
    v1_ctx = next(v for v in ctx["pages"][0]["visuals"] if v["visual_id"] == "v1")
    assert v1_ctx["position"]["x"] == 214 and v1_ctx["position"]["y"] == 120
    assert v1_ctx["local_position"]["x"] == 14 and v1_ctx["local_position"]["y"] == 20
    assert v1_ctx["group_chain"] == ["g_inner", "g_outer"]
    vh_ctx = next(v for v in ctx["pages"][0]["visuals"] if v["visual_id"] == "v_hidden_child")
    assert vh_ctx["effective_hidden"] is True

    # composition_facts also resolves canvas-space and skips hidden-group child
    comp = composition_facts(read_report_files(report))
    comp_ids = {v["visual"] for v in comp[0]["visuals"]}
    assert "v_hidden_child" not in comp_ids
    v1_comp = next(v for v in comp[0]["visuals"] if v["visual"] == "v1")
    assert v1_comp["position"]["x"] == 214 and v1_comp["position"]["y"] == 120
    assert v1_comp["local_position"]["x"] == 14 and v1_comp["local_position"]["y"] == 20

    # Render a 640x360 framed canvas at exact 6/5 scale (768x432) inside 900x600.
    # Paint a bright GREEN marker inside v1's TRUE canvas rect (214..294, 120..180)
    # and a RED decoy inside the WRONG local rect (14..94, 20..80).
    renders = tmp_path / "grp" / "renders"
    renders.mkdir()
    width, height, page_w, page_h = 900, 600, 768, 432
    top_margin = (height - page_h) // 2  # 84
    rows: list[bytearray] = []
    for y in range(height):
        row = bytearray([255, 255, 255] * width)
        if top_margin <= y < top_margin + page_h:
            cy = y - top_margin
            for x in range(page_w):
                rgb = [240, 245, 246]
                # Decoy at local (14..94, 20..80) * 6/5 = (17..113, 24..96)
                if 20 <= x <= 110 and 28 <= cy <= 92:
                    rgb = [220, 20, 20]
                # True visual at canvas (214..294, 120..180) * 6/5 = (256..353, 144..216)
                if 260 <= x <= 348 and 148 <= cy <= 212:
                    rgb = [16, 185, 129]
                row[3 * x:3 * x + 3] = bytes(rgb)
        for x in range(page_w, width):
            rgb = [179, 176, 173] if x in (page_w, page_w + 1) else [255, 255, 255]
            row[3 * x:3 * x + 3] = bytes(rgb)
        rows.append(row)
    _write_rgb_png(renders / "P1.png", width, height, rows)
    _make_manifest_for_bundle(report, renders, "P1", (640, 360))

    bundle_dir = tmp_path / "grp" / "bundle"
    review_bundle.pack(str(report), str(renders), str(bundle_dir), "fixer-test")
    regions_dir = tmp_path / "grp" / "regions"
    built = build_regions(str(bundle_dir), str(regions_dir), padding_px=0, report=str(report))
    # Only v1 (group containers and hidden-group child excluded automatically)
    assert [r["visual_id"] for r in built["regions"]] == ["v1"]
    rec = built["regions"][0]
    assert rec["rect_pbir"] == {"x": 214, "y": 120, "width": 80, "height": 60}
    assert rec["target_bbox_px"] == [256, 144, 353, 216]
    assert verify_regions(str(bundle_dir), str(regions_dir), report=str(report))["status"] == "verified"

    # Explicit selection of group container or hidden-group child MUST fail closed.
    with pytest.raises(RegionError, match="visualGroup container"):
        build_regions(str(bundle_dir), str(tmp_path / "grp" / "r_grp"),
                      selectors=[("P1", "g_outer")])
    with pytest.raises(RegionError, match="hidden"):
        build_regions(str(bundle_dir), str(tmp_path / "grp" / "r_hid"),
                      selectors=[("P1", "v_hidden_child")])

    # NEGATIVE CONTROL: lossless crop at WRONG local location (14, 20) MUST NOT verify!
    from vqs.evidence import _decode_png, _unfilter_scanlines
    from vqs.evidence import digest as file_digest
    from vqs.visual.regions import _encode_crop, _region_pixels

    forged_dir = tmp_path / "grp" / "forged_regions"
    forged_dir.mkdir()
    cw, _ch, cc, cpng = _decode_png(bundle_dir / "canvas-P1.png")
    samples = _unfilter_scanlines(cw, cc, cpng)
    wrong_box = [16, 24, 113, 96]  # local (14, 20, 80, 60) * 6/5
    wrong_px = _region_pixels(samples, cw, cc, wrong_box)
    wrong_png = forged_dir / "region-0001.png"
    wrong_png.write_bytes(_encode_crop(
        wrong_px, wrong_box[2] - wrong_box[0], wrong_box[3] - wrong_box[1], cc))
    forged_manifest = json.loads((regions_dir / "regions.json").read_text(encoding="utf-8"))
    forged_manifest["regions"][0].update({
        "rect_pbir": {"x": 14, "y": 20, "width": 80, "height": 60},
        "target_bbox_px": wrong_box,
        "context_bbox_px": wrong_box,
        "crop_pixels": [wrong_box[2] - wrong_box[0], wrong_box[3] - wrong_box[1]],
        "crop_sha256": file_digest(wrong_png),
    })
    (forged_dir / "regions.json").write_text(
        json.dumps(forged_manifest, indent=2), encoding="utf-8")
    with pytest.raises(RegionError):
        verify_regions(str(bundle_dir), str(forged_dir), report=str(report))


def test_s41_03_rotated_or_dangling_group_fails_closed(tmp_path: Path) -> None:
    """Unsupported group rotation or dangling parentGroupName blocks inventory."""
    rotated = _single_page_report(tmp_path / "rot", (640, 360), {
        "g1": {
            "name": "g1",
            "position": {"x": 50, "y": 50, "width": 200, "height": 150, "z": 10, "angle": 15},
            "visualGroup": {"displayName": "Rotated", "groupMode": "ScaleMode"},
        },
        "v1": {
            "name": "v1",
            "parentGroupName": "g1",
            "position": {"x": 10, "y": 10, "width": 80, "height": 60, "z": 20},
            "visual": {"visualType": "card"},
        },
    })
    found = read_report_files(rotated)
    assert any(i["rule"] == "visual_group_invalid" and i.get("detail") == "unsupported_group_rotation"
               for i in found["issues"]), found["issues"]
    with pytest.raises(ValueError, match="visual_group_invalid"):
        report_context(rotated)


# ---------------------------------------------------------------------------
# Second independent review (#6195048187) residual regressions: S41-01 & S41-02
# ---------------------------------------------------------------------------

def test_s41_01_readiness_probes_all_33_required_tables_and_catches_empty_33rd() -> None:
    """S41-01 residual: 33 required tables must NEVER be silently truncated at 32."""
    tables = [f"T{i:02d}" for i in range(32)] + ["ZZ Fact"]
    scope = ModelingScope(source_sha256="a" * 64)

    def _run(zz_rows: int) -> dict:
        client = StdioModelingClient(target_pid=555)
        client._model = "localhost:60000/WideModel"

        def vendor(tool: str, req: dict) -> dict:
            op = req["operation"]
            if op == "GetStats":
                return {
                    "operation": op,
                    "data": {"Tables": [{"name": t, "columnCount": 4} for t in tables]},
                }
            if op == "Execute":
                n = zz_rows if "ZZ Fact" in req["query"] else 6
                return {"operation": op, "data": {"rows": [{"[n]": n}]}}
            raise AssertionError((tool, req))

        client._call = vendor  # type: ignore[method-assign]
        return client.readiness(scope, required_tables=tuple(tables))

    # Negative control: 32 populated + empty 33rd table MUST fail closed.
    bad = _run(zz_rows=0)
    assert bad["populated"] is False
    assert "ZZ Fact" in bad["empty_tables"]
    assert len(bad["probed_tables"]) == 33
    assert bad["table_counts"]["ZZ Fact"] == 0

    # Positive control: all 33 populated -> PASS with all 33 probed.
    good = _run(zz_rows=144)
    assert good["populated"] is True
    assert len(good["probed_tables"]) == 33
    assert "ZZ Fact" in good["probed_tables"]

    # Safety bound negative control: exceeding _MAX_READINESS_TABLES fails closed.
    huge_tables = [f"Wide{i:03d}" for i in range(300)]
    client = StdioModelingClient(target_pid=555)
    client._model = "localhost:60000/HugeModel"

    def huge_vendor(tool: str, req: dict) -> dict:
        if req["operation"] == "GetStats":
            return {
                "operation": "GetStats",
                "data": {"Tables": [{"name": t, "columnCount": 2} for t in huge_tables]},
            }
        raise AssertionError("must fail closed before probing")

    client._call = huge_vendor  # type: ignore[method-assign]
    bounded = client.readiness(scope)
    assert bounded["populated"] is False
    assert "bound" in bounded["detail"].lower()


@pytest.mark.parametrize("table_entry,expect_populated", [
    ({"name": "_StagingFact", "columnCount": 8}, False),
    ({"name": "_StagingFact"}, False),
    ({"name": "_Measures", "columnCount": 8}, False),
    ({"name": "_Measures", "columnCount": 0}, True),
    ({"name": "_Measures"}, True),
])
def test_s41_01_underscore_prefixed_data_table_not_excused_as_auxiliary(
    table_entry: dict, expect_populated: bool,
) -> None:
    """S41-01 residual: leading underscore never excuses a data-bearing table."""
    client = StdioModelingClient(target_pid=555)
    client._model = "localhost:60000/AuxModel"
    tname = table_entry["name"]

    def vendor(tool: str, req: dict) -> dict:
        op = req["operation"]
        if op == "GetStats":
            return {
                "operation": op,
                "data": {"Tables": [{"name": "Dim Line", "columnCount": 4}, table_entry]},
            }
        if op == "Execute":
            n = 6 if "Dim Line" in req["query"] else 0
            return {"operation": op, "data": {"rows": [{"[n]": n}]}}
        raise AssertionError((tool, req))

    client._call = vendor  # type: ignore[method-assign]
    res = client.readiness(ModelingScope(source_sha256="a" * 64))
    assert res["populated"] is expect_populated, res
    if not expect_populated:
        assert tname in res["empty_tables"]
        assert tname not in res["auxiliary_empty_tables"]
    else:
        assert tname in res["auxiliary_empty_tables"]


def test_s41_01_bound_report_tables_extracts_nested_aggregation_hierarchy_and_measure_deps(
    tmp_path: Path,
) -> None:
    """S41-01 residual: nested Aggregation/HierarchyLevel and TMDL measure deps."""
    info = {
        "pages": [{
            "id": "P1",
            "visuals": [{
                "visual_id": "v1",
                "field_bindings": {
                    "Category": [{
                        "field": {
                            "Column": {
                                "Expression": {"SourceRef": {"Entity": "Dim Line"}},
                                "Property": "Line",
                            },
                        },
                    }],
                    "Y": [{
                        "field": {
                            "Aggregation": {
                                "Expression": {
                                    "Column": {
                                        "Expression": {"SourceRef": {"Entity": "Production"}},
                                        "Property": "Units",
                                    },
                                },
                                "Function": 0,
                            },
                        },
                    }],
                    "Date": [{
                        "field": {
                            "HierarchyLevel": {
                                "Expression": {
                                    "Hierarchy": {
                                        "Expression": {"SourceRef": {"Entity": "Calendar"}},
                                        "Hierarchy": "Date Hierarchy",
                                    },
                                },
                                "Level": "Year",
                            },
                        },
                    }],
                },
            }],
        }],
    }
    assert _bound_report_tables(info) == ("Calendar", "Dim Line", "Production")

    # Measure-only visual with local TMDL resolves transitive fact tables;
    # without local TMDL, conservatively requests full-model readiness.
    tmdl = (
        "table _Measures\n"
        "\tmeasure 'Total Output' = [Base Output] + COUNTROWS('Quality')\n"
        "\tmeasure 'Base Output' = SUM('Production'[Units])\n"
    )
    report, model = _s16_project(tmp_path / "meas_proj", tmdl)
    (model / "definition" / "tables" / "Production.tmdl").write_text(
        "table Production\n\tcolumn Units\n", encoding="utf-8",
    )
    (model / "definition" / "tables" / "Quality.tmdl").write_text(
        "table Quality\n\tcolumn DefectId\n", encoding="utf-8",
    )
    meas_info = {
        "pages": [{
            "id": "P1",
            "visuals": [{
                "visual_id": "kpi1",
                "field_bindings": {
                    "Values": [{
                        "field": {
                            "Measure": {
                                "Expression": {"SourceRef": {"Entity": "_Measures"}},
                                "Property": "Total Output",
                            },
                        },
                    }],
                },
            }],
        }],
    }
    tables_with_tmdl, needs_full_with_tmdl = _bound_report_scope(meas_info, report)
    assert tables_with_tmdl == ("Production", "Quality", "_Measures")
    assert needs_full_with_tmdl is False

    tables_no_tmdl, needs_full_no_tmdl = _bound_report_scope(meas_info, None)
    assert tables_no_tmdl == ("_Measures",)
    assert needs_full_no_tmdl is True

    # Confirm require_full_model=True catches an empty unreferenced fact table.
    client = StdioModelingClient(target_pid=555)
    client._model = "localhost:60000/MeasModel"

    def vendor(tool: str, req: dict) -> dict:
        op = req["operation"]
        if op == "GetStats":
            return {
                "operation": op,
                "data": {"Tables": [
                    {"name": "_Measures", "columnCount": 0},
                    {"name": "Dim Line", "columnCount": 4},
                    {"name": "Production", "columnCount": 11},
                ]},
            }
        if op == "Execute":
            q = req["query"]
            n = 6 if "Dim Line" in q else 0
            return {"operation": op, "data": {"rows": [{"[n]": n}]}}
        raise AssertionError((tool, req))

    client._call = vendor  # type: ignore[method-assign]
    res = client.readiness(
        ModelingScope(source_sha256="a" * 64),
        required_tables=("_Measures", "Dim Line"),
        require_full_model=True,
    )
    assert res["populated"] is False
    assert "Production" in res["empty_tables"]


def test_s41_01_call_readiness_propagates_runtime_typeerror_and_validates_coverage() -> None:
    """S41-01 residual: no unscoped retry on TypeError; require full probed coverage."""
    scope = ModelingScope(source_sha256="a" * 64)

    class FailingScopedPort:
        def __init__(self) -> None:
            self.calls = 0

        def readiness(self, s: ModelingScope, *, required_tables=None):
            self.calls += 1
            raise TypeError("internal scoped readiness bug")

    port = FailingScopedPort()
    with pytest.raises(TypeError, match="internal scoped readiness bug"):
        _call_readiness(port, scope, ("Dim Line", "Production"))
    assert port.calls == 1

    base_payload = {
        "populated": True,
        "method": "modeling-mcp:repeat-query",
        "probe_table": "Dim Line",
        "query_hash": "a" * 64,
        "rowcount": 1,
        "data_rows": 6,
        "scope_echo": {"model": "localhost:60000/M", "source_sha256": "a" * 64},
    }
    # Missing required table from probed_tables MUST fail closed.
    with pytest.raises(OSError, match="required table\\(s\\) not probed: Production"):
        _validated_readiness(
            {**base_payload, "probed_tables": ["Dim Line"]},
            requested_scope=scope,
            required_tables=("Dim Line", "Production"),
        )
    # Missing probed_tables altogether when required_tables enforced MUST fail closed.
    with pytest.raises(OSError, match="probed_tables missing"):
        _validated_readiness(
            base_payload,
            requested_scope=scope,
            required_tables=("Dim Line", "Production"),
        )
    # Self-inconsistent payload declaring required_tables omitted from probed_tables.
    with pytest.raises(OSError, match="required table\\(s\\) not probed: Production"):
        _validated_readiness(
            {
                **base_payload,
                "required_tables": ["Dim Line", "Production"],
                "probed_tables": ["Dim Line"],
            },
            requested_scope=scope,
            enforce_required_tables=False,
        )
    # Complete coverage passes cleanly.
    ok = _validated_readiness(
        {**base_payload, "probed_tables": ["Dim Line", "Production"]},
        requested_scope=scope,
        required_tables=("Dim Line", "Production"),
    )
    assert ok["probed_tables"] == ["Dim Line", "Production"]


def test_s41_02_compare_renders_supports_rounded_scale_960x667_positive_and_negative(
    tmp_path: Path,
) -> None:
    """S41-02 residual: compare_renders handles rounded 960x667 (2/3x667/1000) canvas."""
    from vqs.pbir import source_digest
    from vqs.visual.compare import compare_renders

    canvas = (1440, 1000)
    visuals_base = {
        "v1": {
            "name": "v1",
            "position": {"x": 60, "y": 80, "width": 300, "height": 180, "z": 100},
            "visual": {"visualType": "card"},
        },
        "v2": {
            "name": "v2",
            "position": {"x": 480, "y": 80, "width": 300, "height": 180, "z": 200},
            "visual": {"visualType": "card"},
        },
    }
    visuals_cand = {
        "v1": {
            "name": "v1",
            "position": {"x": 60, "y": 80, "width": 300, "height": 180, "z": 100},
            "visual": {
                "visualType": "card",
                "objects": {"general": [{"properties": {
                    "vqsTestMarker": {"expr": {"Literal": {"Value": "'edited'"}}},
                }}]},
            },
        },
        "v2": visuals_base["v2"],
    }
    base_rep = _single_page_report(tmp_path / "base_rep", canvas, visuals_base)
    cand_rep = _single_page_report(tmp_path / "cand_rep", canvas, visuals_cand)

    def _framed_with_mark(path: Path, mark: tuple[int, int, int, int] | None = None) -> Path:
        width, height, page_w, page_h = 1200, 800, 960, 667
        top_margin = (height - page_h) // 2  # 66
        bot_edge = top_margin + page_h
        rows: list[bytearray] = []
        for y in range(height):
            row = bytearray([255, 255, 255] * width)
            if top_margin <= y < bot_edge:
                cy = y - top_margin
                for x in range(page_w):
                    row[3 * x:3 * x + 3] = bytes([240, 245, 246])
                if cy == 80:
                    for x in range(40, 220):
                        row[3 * x:3 * x + 3] = bytes([27, 48, 60])
                if mark is not None:
                    mx0, my0, mx1, my1 = mark
                    if my0 <= cy < my1:
                        for x in range(mx0, mx1):
                            row[3 * x:3 * x + 3] = bytes([200, 30, 40])
            elif bot_edge <= y < min(height, bot_edge + 12):
                v = min(255, 228 + (y - bot_edge) * 2)
                for x in range(page_w):
                    row[3 * x:3 * x + 3] = bytes([v, v, v])
            row[3 * page_w:3 * page_w + 3] = bytes([179, 176, 173])
            row[3 * (page_w + 1):3 * (page_w + 2)] = bytes([179, 176, 173])
            rows.append(row)
        return _write_rgb_png(path, width, height, rows)

    def _write_renders(
        renders: Path, report: Path, mark: tuple[int, int, int, int] | None = None,
    ) -> Path:
        renders.mkdir(parents=True, exist_ok=True)
        png = _framed_with_mark(renders / "P1.png", mark=mark)
        manifest = {
            "source_sha256": source_digest(report),
            "page_images": {"P1": "P1.png"},
            "files": {"P1.png": hashlib.sha256(png.read_bytes()).hexdigest()},
            "pixels": {"P1": [1200, 800]},
            "canvas": list(canvas),
            "scale": 1,
            "bridge_version": [1, 0, 0],
            "desktop": {"desktop_version": "2.159"},
            "calibration": {"canvas_width": canvas[0], "canvas_height": canvas[1], "scale": 1},
            "modeling": {"status": "ready"},
            "data_readiness": {
                "populated": True, "rowcount": 1, "data_rows": 42,
                "query_hash": "c" * 64, "method": "modeling-mcp:repeat-query",
            },
        }
        (renders / "capture-manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8")
        return renders

    # v1 PBIR (60, 80, 300, 180) at 960x667 -> x: [40, 240), y: [53, 174).
    b_renders = _write_renders(tmp_path / "r_base", base_rep)
    c_inside = _write_renders(tmp_path / "r_inside", cand_rep, mark=(60, 70, 120, 120))
    ok = compare_renders(
        b_renders, c_inside, baseline_report=base_rep, candidate_report=cand_rep,
    )
    page_ok = ok["pages"][0]
    assert page_ok["effective_scale"] == "2/3x667/1000"
    assert page_ok["status"] == "pass", page_ok
    assert page_ok["pixels_changed"] == 60 * 50
    assert page_ok["pixels_unexplained"] == 0
    assert page_ok["edited_visuals"] == ["v1"]
    assert page_ok["attributed_rects"] == [[40, 53, 240, 174], [40, 53, 240, 174]]

    # Negative control: pixel change inside unedited v2 (x: 320..520) MUST fail.
    c_outside = _write_renders(tmp_path / "r_outside", cand_rep, mark=(350, 70, 390, 110))
    bad = compare_renders(
        b_renders, c_outside, baseline_report=base_rep, candidate_report=cand_rep,
    )
    page_bad = bad["pages"][0]
    assert page_bad["effective_scale"] == "2/3x667/1000"
    assert page_bad["status"] == "fail", page_bad
    assert page_bad["pixels_unexplained"] == 40 * 40
    assert bad["pages_failed"] == ["P1"]


# ---------------------------------------------------------------------------
# Third independent review (#6195928786) S41-01 inventory reconciliation
# ---------------------------------------------------------------------------

def test_s41_01_full_model_reconciles_partial_getstats_with_list_negative_and_positive() -> None:
    """Exact #6195928786 probe: TableCount=2, tableNames=['Dim Line'] + complete List."""
    scope = ModelingScope(source_sha256="a" * 64)

    def _run(
        *,
        stats_data: dict,
        list_data: object,
        prod_rows: int,
        required_tables: tuple[str, ...] | None = ("Dim Line",),
        require_full_model: bool = True,
    ) -> tuple[dict, list[tuple[str, str]]]:
        client = StdioModelingClient(target_pid=555)
        client._model = "localhost:60000/ReconcileModel"
        calls: list[tuple[str, str]] = []

        def vendor(tool: str, req: dict) -> dict:
            op = req["operation"]
            calls.append((tool, op))
            if tool == "model_operations" and op == "GetStats":
                return {"operation": op, "data": stats_data}
            if tool == "table_operations" and op == "List":
                if isinstance(list_data, Exception):
                    raise list_data
                return {"operation": op, "data": list_data}
            if tool == "dax_query_operations" and op == "Execute":
                q = req["query"]
                n = 6 if "Dim Line" in q else prod_rows
                return {"operation": op, "data": {"rows": [{"[n]": n}]}}
            raise AssertionError((tool, req))

        client._call = vendor  # type: ignore[method-assign]
        res = client.readiness(
            scope,
            required_tables=required_tables,
            require_full_model=require_full_model,
        )
        return res, calls

    complete_list = [
        {"name": "Dim Line", "columnCount": 4},
        {"name": "Production", "columnCount": 11},
    ]

    # Exact reproduced negative control: Dim Line=6, Production=0 -> MUST fail closed!
    neg, neg_calls = _run(
        stats_data={"TableCount": 2, "tableNames": ["Dim Line"]},
        list_data=complete_list,
        prod_rows=0,
        required_tables=("Dim Line",),
        require_full_model=True,
    )
    assert ("table_operations", "List") in neg_calls
    assert neg["populated"] is False
    assert "Production" in neg["empty_tables"]
    assert neg["probed_tables"] == ["Dim Line", "Production"]
    assert neg["table_counts"] == {"Dim Line": 6, "Production": 0}

    # Also verify unscoped readiness triggers the exact same reconciliation.
    neg_unscoped, _ = _run(
        stats_data={"TableCount": 2, "tableNames": ["Dim Line"]},
        list_data=complete_list,
        prod_rows=0,
        required_tables=None,
        require_full_model=False,
    )
    assert neg_unscoped["populated"] is False
    assert "Production" in neg_unscoped["empty_tables"]

    # Also verify TableCount=2 contradicting a 1-entry Tables list reconciles via List.
    neg_tables_short, _ = _run(
        stats_data={"TableCount": 2, "Tables": [{"name": "Dim Line", "columnCount": 4}]},
        list_data=complete_list,
        prod_rows=0,
        required_tables=("Dim Line",),
        require_full_model=True,
    )
    assert neg_tables_short["populated"] is False
    assert "Production" in neg_tables_short["empty_tables"]

    # Corresponding all-populated positive control -> PASS with full-model coverage.
    pos, pos_calls = _run(
        stats_data={"TableCount": 2, "tableNames": ["Dim Line"]},
        list_data=complete_list,
        prod_rows=216,
        required_tables=("Dim Line",),
        require_full_model=True,
    )
    assert ("table_operations", "List") in pos_calls
    assert pos["populated"] is True
    assert pos["probed_tables"] == ["Dim Line", "Production"]
    assert pos["table_counts"] == {"Dim Line": 6, "Production": 216}
    assert pos["declared_table_count"] == 2
    assert pos["coverage"] == "full_model"

    # Explicit required-scope (require_full_model=False) preserves scoped behavior.
    scoped_only, scoped_calls = _run(
        stats_data={"TableCount": 2, "tableNames": ["Dim Line"]},
        list_data=complete_list,
        prod_rows=0,
        required_tables=("Dim Line",),
        require_full_model=False,
    )
    assert scoped_only["populated"] is True
    assert scoped_only["probed_tables"] == ["Dim Line"]
    assert scoped_only["coverage"] == "required_tables"
    assert ("table_operations", "List") not in scoped_calls


@pytest.mark.parametrize("case,list_data", [
    ("incomplete_list_only_one_table", [{"name": "Dim Line", "columnCount": 4}]),
    ("empty_list", []),
    ("list_raises_modeling_error", LiveModelingError("List unavailable")),
    ("duplicate_names_in_list", [{"name": "Dim Line"}, {"name": "dim line"}]),
    ("malformed_entry_in_list", [{"name": "Dim Line"}, {"name": ""}]),
    ("contradictory_omits_getstats_table", [{"name": "Other A"}, {"name": "Other B"}]),
])
def test_s41_01_incomplete_duplicate_malformed_or_contradictory_list_fails_closed(
    case: str, list_data: object,
) -> None:
    """Never certify partial, duplicate, malformed, or contradictory inventory."""
    scope = ModelingScope(source_sha256="a" * 64)
    client = StdioModelingClient(target_pid=555)
    client._model = "localhost:60000/BadInventory"
    executed: list[str] = []

    def vendor(tool: str, req: dict) -> dict:
        op = req["operation"]
        if tool == "model_operations" and op == "GetStats":
            return {"operation": op, "data": {"TableCount": 2, "tableNames": ["Dim Line"]}}
        if tool == "table_operations" and op == "List":
            if isinstance(list_data, Exception):
                raise list_data
            return {"operation": op, "data": list_data}
        if tool == "dax_query_operations" and op == "Execute":
            executed.append(req["query"])
            return {"operation": op, "data": {"rows": [{"[n]": 6}]}}
        raise AssertionError((tool, req))

    client._call = vendor  # type: ignore[method-assign]
    res = client.readiness(
        scope, required_tables=("Dim Line",), require_full_model=True,
    )
    assert res["populated"] is False, (case, res)
    assert executed == [], (case, "must fail closed before probing partial inventory")


def test_s41_01_unsupported_full_model_port_cannot_silently_downgrade() -> None:
    """Partial scoped port lacking require_full_model MUST fail closed, never downgrade."""
    scope = ModelingScope(source_sha256="a" * 64)

    class PartialScopedPort:
        def __init__(self) -> None:
            self.calls = 0

        def readiness(self, s: ModelingScope, *, required_tables=None):
            self.calls += 1
            return {"populated": True}

    port = PartialScopedPort()
    with pytest.raises(OSError, match="refusing to downgrade full-model readiness"):
        _call_readiness(port, scope, ("Dim Line",), require_full_model=True)
    assert port.calls == 0

    # Validating enforced full-model readiness rejects partial coverage payloads.
    base_payload = {
        "populated": True,
        "method": "modeling-mcp:repeat-query",
        "probe_table": "Dim Line",
        "query_hash": "a" * 64,
        "rowcount": 1,
        "data_rows": 6,
        "probed_tables": ["Dim Line"],
        "scope_echo": {"model": "localhost:60000/M", "source_sha256": "a" * 64},
    }
    with pytest.raises(OSError, match="full-model coverage not certified"):
        _validated_readiness(
            {**base_payload, "coverage": "required_tables"},
            requested_scope=scope,
            required_tables=("Dim Line",),
            require_full_model=True,
            enforce_full_model=True,
        )
    with pytest.raises(OSError, match="probed_tables count does not match declared_table_count"):
        _validated_readiness(
            {**base_payload, "coverage": "full_model", "declared_table_count": 2},
            requested_scope=scope,
            required_tables=("Dim Line",),
            require_full_model=True,
            enforce_full_model=True,
        )
    ok = _validated_readiness(
        {
            **base_payload,
            "probed_tables": ["Dim Line", "Production"],
            "coverage": "full_model",
            "declared_table_count": 2,
        },
        requested_scope=scope,
        required_tables=("Dim Line",),
        require_full_model=True,
        enforce_full_model=True,
    )
    assert ok["coverage"] == "full_model"
    assert ok["declared_table_count"] == 2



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
