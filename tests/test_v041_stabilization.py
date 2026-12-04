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
from vqs.capture import _validated_readiness
from vqs.pbir import (
    read_report_files,
    report_context,
    resolve_visual_position,
)
from vqs.pipeline import _overlap, _within_page
from vqs.powerbi.author import compile as gate
from vqs.powerbi.cycles import ModelingError, check_model, m_edges, within_let_cycles
from vqs.powerbi.measure import measure_report
from vqs.powerbi.modeling import ModelingScope, StdioModelingClient
from vqs.repair.execute import RepairError, stage_candidate_workspace
from vqs.visual.canvas import (
    CanvasUnproven,
    crop_canvas,
    locate_desktop_canvas,
)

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
