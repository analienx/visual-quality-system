"""Tests for WP-52 deterministic spacing, grid, design-system drift, and source-fidelity audit."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from vqs.visual.spacing_audit import (
    POLICY_SCHEMA,
    SCHEMA,
    audit_report_spacing,
    audit_spacing,
)


def _visual(
    vid: str,
    vtype: str,
    x: float,
    y: float,
    w: float,
    h: float,
    **extra,
) -> dict:
    base = {
        "visual": vid,
        "type": vtype,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 1},
        "parent_group": None,
        "padding": {"top": None, "right": None, "bottom": None, "left": None},
        "title_text": None,
        "title_shown": None,
        "title_font_family": None,
        "title_font_size": None,
        "border_shown": None,
        "border_radius": None,
        "drop_shadow_shown": None,
        "background_shown": None,
        "value_axis_start": None,
        "value_axis_end": None,
        "display_units": None,
        "precision": None,
        "filter_years": [],
        "field_refs": [],
    }
    base.update(extra)
    return base


def test_clean_executive_grid_centered_kpi_and_asymmetric_hero_produce_zero_failures():
    # 1. Clean 3-card row + 2 equal charts with exact 20px margins & 16px gutters.
    clean_grid = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual("c1", "card", 20, 20, 402, 110, title_font_family="Segoe UI", title_font_size=12, border_shown=True, border_radius=8),
            _visual("c2", "card", 438, 20, 402, 110, title_font_family="Segoe UI", title_font_size=12, border_shown=True, border_radius=8),
            _visual("c3", "card", 856, 20, 404, 110, title_font_family="Segoe UI", title_font_size=12, border_shown=True, border_radius=8),
            _visual("ch1", "clusteredColumnChart", 20, 150, 612, 550),
            _visual("ch2", "lineChart", 648, 150, 612, 550),
        ],
    }]
    res_clean = audit_spacing(clean_grid)
    assert res_clean["schema"] == SCHEMA
    assert res_clean["status"] == "clean"
    assert res_clean["findings"] == []

    # 2. Intentional asymmetric hero (840px wide) + narrow sidebar chart (380px wide, >30% width diff).
    asymmetric = [{
        "page": "p2", "width": 1280, "height": 720,
        "visuals": [
            _visual("hero", "clusteredColumnChart", 20, 20, 840, 680),
            _visual("side", "barChart", 880, 20, 380, 680),
        ],
    }]
    res_asym = audit_spacing(asymmetric)
    assert res_asym["status"] == "clean"
    assert res_asym["findings"] == []

    # 3. Single centered KPI card on page produces zero false alarms.
    centered_kpi = [{
        "page": "p3", "width": 1280, "height": 720,
        "visuals": [_visual("kpi1", "kpi", 440, 260, 400, 200)],
    }]
    res_kpi = audit_spacing(centered_kpi)
    assert res_kpi["status"] == "clean"


def test_detects_edge_drift_uneven_gutters_tight_gap_and_peer_sizing():
    pages = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            # Row 1: uneven gutters (4px tight gap, then 40px gap) + height drift (110 vs 122).
            _visual("c1", "card", 20, 20, 300, 110),
            _visual("c2", "card", 324, 20, 300, 122),
            _visual("c3", "card", 664, 20, 300, 110),
            # Row 2: left edge drifts 4px from c1 (x=24 vs x=20).
            _visual("ch1", "clusteredColumnChart", 24, 160, 600, 480),
        ],
    }]
    # Without policy -> review_required (no false auto-fail).
    res_review = audit_spacing(pages)
    assert res_review["status"] == "review_required"
    subtypes = {f["subtype"] for f in res_review["findings"]}
    assert {"edge_alignment_drift", "tight_visual_gutter", "gutter_inconsistency", "peer_size_inconsistency"} <= subtypes
    assert all(f["severity"] == "review" for f in res_review["findings"])

    # With explicit bound policy -> deterministic fail!
    policy = {
        "schema": POLICY_SCHEMA,
        "source_sha256": "a" * 64,
        "rules": {
            "min_page_margin": 16,
            "min_gutter": 12,
            "max_gutter_variance": 4,
            "max_alignment_drift": 1,
            "max_peer_size_delta": 4,
        },
    }
    res_fail = audit_spacing(pages, source_sha256="a" * 64, policy=policy)
    assert res_fail["status"] == "fail"
    assert any(f["evidence_basis"] == "source_policy_violation" and f["severity"] == "fail" for f in res_fail["findings"])


def test_detects_internal_padding_and_design_system_drift():
    pages = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual("c1", "card", 20, 20, 380, 110, padding={"top": 12, "right": 12, "bottom": 12, "left": 12},
                    title_font_family="Segoe UI", title_font_size=12, border_shown=True, border_radius=8),
            _visual("c2", "card", 420, 20, 380, 110, padding={"top": 12, "right": 12, "bottom": 12, "left": 12},
                    title_font_family="Segoe UI", title_font_size=12, border_shown=True, border_radius=8),
            _visual("c3", "card", 820, 20, 380, 110, padding={"top": 0, "right": 0, "bottom": 0, "left": 0},
                    title_font_family="Arial", title_font_size=15, border_shown=True, border_radius=0),
        ],
    }]
    res = audit_spacing(pages)
    subtypes = {f["subtype"] for f in res["findings"]}
    assert "zero_framed_padding" in subtypes
    assert "peer_padding_inconsistency" in subtypes
    assert "inconsistent_title_font_family" in subtypes
    assert "inconsistent_title_font_size" in subtypes
    assert "inconsistent_border_radius" in subtypes

    # Enforced policy promotes design-system drift and min padding to fail.
    policy = {
        "schema": POLICY_SCHEMA,
        "source_sha256": "b" * 64,
        "rules": {"min_container_padding": 8, "enforce_design_system_consistency": True},
    }
    res_enforced = audit_spacing(pages, source_sha256="b" * 64, policy=policy)
    assert res_enforced["status"] == "fail"
    assert any(f["subtype"] == "declared_padding_below_minimum" and f["severity"] == "fail" for f in res_enforced["findings"])
    assert any(f["subtype"] == "inconsistent_title_font_family" and f["severity"] == "fail" for f in res_enforced["findings"])


def test_detects_source_fidelity_axis_clip_currency_and_stale_year():
    pages = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual(
                "rev_chart", "clusteredColumnChart", 20, 20, 600, 400,
                title_text="2024 Revenue (EUR)",
                value_axis_start=0.0,
                value_axis_end=100.0,
                filter_years=["2025"],
                field_refs=["Sales.Revenue"],
            ),
        ],
    }]
    res = audit_spacing(
        pages,
        data_bounds={("p1", "rev_chart"): {"min": 10.0, "max": 240.0}},
        measure_formats={"Sales.Revenue": "$#,0"},
    )
    assert res["status"] == "fail"
    by_subtype = {f["subtype"]: f for f in res["findings"]}
    assert by_subtype["axis_range_clips_data"]["severity"] == "fail"
    assert by_subtype["title_format_unit_mismatch"]["severity"] == "fail"
    assert by_subtype["title_filter_year_mismatch"]["severity"] == "review"


def test_audit_report_spacing_reads_pbir_and_extracts_padding_axis_and_filters(tmp_path: Path):
    report = tmp_path / "Demo.Report"
    (report / "definition").mkdir(parents=True)
    (report / "definition.pbir").write_text(json.dumps({"version": "4.0", "datasetReference": {}}), encoding="utf-8")
    (report / "definition" / "version.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0",
    }), encoding="utf-8")
    (report / "definition" / "report.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json",
    }), encoding="utf-8")
    pages_dir = report / "definition" / "pages"
    pages_dir.mkdir(parents=True)
    (pages_dir / "pages.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": ["p1"],
    }), encoding="utf-8")
    p1 = pages_dir / "p1"
    (p1 / "visuals" / "v1").mkdir(parents=True)
    (p1 / "page.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.0.0/schema.json",
        "name": "p1", "displayName": "Overview", "width": 1280, "height": 720,
    }), encoding="utf-8")
    (p1 / "visuals" / "v1" / "visual.json").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": "v1",
        "position": {"x": 20, "y": 20, "width": 500, "height": 300, "z": 1},
        "filterConfig": {"filters": [{"filter": {"Where": [{"Condition": {"Literal": {"Value": "'2025'"}}}]}}]},
        "visual": {
            "visualType": "clusteredColumnChart",
            "query": {"queryState": {"Y": {"projections": [{
                "field": {"Measure": {"Expression": {"SourceRef": {"Entity": "Sales"}}, "Property": "Rev"}},
            }]}}},
            "objects": {"valueAxis": [{"properties": {"end": {"expr": {"Literal": {"Value": "100D"}}}}}]},
            "visualContainerObjects": {
                "title": [{"properties": {"text": {"expr": {"Literal": {"Value": "'2024 Sales (EUR)'"}}}}}],
                "border": [{"properties": {"show": {"expr": {"Literal": {"Value": "true"}}}}}],
                "padding": [{"properties": {"left": {"expr": {"Literal": {"Value": "0D"}}}}}],
            },
        },
    }), encoding="utf-8")
    res = audit_report_spacing(
        report,
        data_bounds={("p1", "v1"): {"min": 0.0, "max": 180.0}},
        measure_formats={"Sales.Rev": "$#,0"},
    )
    subtypes = {f["subtype"] for f in res["findings"]}
    assert {"zero_framed_padding", "axis_range_clips_data", "title_format_unit_mismatch", "title_filter_year_mismatch"} <= subtypes
    assert res["fidelity_coverage"]["data_bounds_supplied"] is True
    assert res["fidelity_coverage"]["measure_formats_source"] == "explicit"

    # F05: without data_bounds, unchecked_fidelity_rules explicitly lists axis_range_clips_data!
    res_no_bounds = audit_report_spacing(report)
    assert "axis_range_clips_data" in res_no_bounds["fidelity_coverage"]["unchecked_fidelity_rules"]


def test_f08_vertical_gutters_and_filter_exclusion_year_semantics(tmp_path: Path):
    """F08: vertical column gutter unevenness detected; excluded year in filter is NOT inclusion."""
    # 1. Vertical column of 3 cards with uneven vertical gaps (4px vs 44px).
    pages = [{
        "page": "p1", "width": 800, "height": 600,
        "visuals": [
            _visual("v1", "card", 20, 20, 200, 100),
            _visual("v2", "card", 20, 124, 200, 100),  # 4px vertical gap
            _visual("v3", "card", 20, 268, 200, 100),  # 44px vertical gap
        ],
    }]
    res = audit_spacing(pages)
    vgut = [
        f for f in res["findings"]
        if f["subtype"] == "gutter_inconsistency" and f["measured_discrepancy"].get("axis") == "vertical"
    ]
    assert len(vgut) == 1
    assert vgut[0]["measured_discrepancy"]["gaps_px"] == [4.0, 44.0]

    # 2. Filter EXCLUDING 2025 (Not / isInvertedSelectionMode) must NOT contradict title '2024 Sales'.
    from vqs.visual.composition import _extract_filter_years

    excluded_not = {"filters": [{"filter": {"Where": [{"Condition": {"Not": {"Expression": {"Literal": {"Value": "'2025'"}}}}}]}}]}
    excluded_inv = {"filters": [{"isInvertedSelectionMode": True, "filter": {"Where": [{"Condition": {"Literal": {"Value": "'2025'"}}}]}}]}
    assert _extract_filter_years(excluded_not) == []
    assert _extract_filter_years(excluded_inv) == []


def test_malformed_spacing_inputs_and_unbound_policy_fail_closed():
    with pytest.raises(TypeError):
        audit_spacing("not-a-list")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="bound"):
        audit_spacing(
            [],
            source_sha256="a" * 64,
            policy={"schema": POLICY_SCHEMA, "source_sha256": "b" * 64, "rules": {"min_gutter": 8}},
        )
    with pytest.raises(ValueError, match="unsupported"):
        audit_spacing([], policy={"schema": POLICY_SCHEMA, "rules": {"unknown_rule": 5}})
    res_unknown = audit_spacing([{"page": "p1", "width": 0, "height": 720, "visuals": []}])
    assert res_unknown["status"] == "unknown"


def test_stacked_title_subtitle_textboxes_exempt_while_textbox_to_card_collision_flags():
    # Stacked Title + Subtitle textboxes at 0px gap followed by 16px gutters below -> clean!
    clean_header = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual("Title_1", "textbox", 24, 24, 608, 42),
            _visual("Subtitle", "textbox", 24, 66, 608, 34),
            _visual("c1", "card", 24, 116, 296, 96),
            _visual("ch1", "clusteredColumnChart", 24, 228, 608, 226),
            _visual("ch2", "clusteredBarChart", 24, 470, 608, 226),
        ],
    }]
    res_clean = audit_spacing(clean_header)
    assert res_clean["status"] == "clean"
    assert res_clean["findings"] == []

    # Negative control: Subtitle touching KPI card at 0px MUST still flag tight_visual_gutter.
    colliding = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual("Title_1", "textbox", 24, 16, 608, 56),
            _visual("Subtitle", "textbox", 24, 72, 608, 32),
            _visual("c1", "card", 24, 104, 296, 96),
        ],
    }]
    res_bad = audit_spacing(colliding)
    tight = [f for f in res_bad["findings"] if f["subtype"] == "tight_visual_gutter"]
    assert len(tight) == 1
    assert tight[0]["visual_id"] == "c1"

    # Negative control: non-abutting stacked textboxes (gap > 4px) MUST still be checked for gutter spread.
    wide_tb = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual("tb1", "textbox", 24, 24, 608, 40),
            _visual("tb2", "textbox", 24, 76, 608, 40),   # 12px gap (>4px, not abutting header)
            _visual("c1", "card", 24, 176, 608, 100),     # 60px gap -> 48px spread
        ],
    }]
    assert any(f["subtype"] == "gutter_inconsistency" for f in audit_spacing(wide_tb)["findings"])


def test_slicer_zero_padding_exempt_by_default_but_chart_and_explicit_policy_enforce():
    pages = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual(
                "s1", "slicer", 960, 24, 296, 76,
                slicer_mode="Dropdown",
                border_shown=True,
                padding={"top": 0, "right": 0, "bottom": 0, "left": 0},
            ),
        ],
    }]
    # Default heuristic: dropdown slicer with 0px container padding is clean.
    res_default = audit_spacing(pages)
    assert res_default["status"] == "clean"
    assert res_default["findings"] == []

    # Non-dropdown slicer (e.g. Tile or unset mode) with 0px framed padding MUST still flag.
    tile_slicer = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual(
                "s_tile", "slicer", 960, 24, 296, 76,
                slicer_mode="Tile",
                border_shown=True,
                padding={"top": 0, "right": 0, "bottom": 0, "left": 0},
            ),
        ],
    }]
    assert any(f["subtype"] == "zero_framed_padding" for f in audit_spacing(tile_slicer)["findings"])

    # Explicit policy still enforces min_container_padding on slicers.
    policy = {"schema": POLICY_SCHEMA, "source_sha256": "c" * 64, "rules": {"min_container_padding": 4}}
    res_policy = audit_spacing(pages, source_sha256="c" * 64, policy=policy)
    assert res_policy["status"] == "fail"
    assert any(f["subtype"] == "declared_padding_below_minimum" for f in res_policy["findings"])

    # Framed chart with 0px padding MUST still flag zero_framed_padding.
    chart_page = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual(
                "ch1", "clusteredBarChart", 24, 24, 500, 300,
                border_shown=True,
                padding={"top": 0, "right": 0, "bottom": 0, "left": 0},
            ),
        ],
    }]
    assert any(f["subtype"] == "zero_framed_padding" for f in audit_spacing(chart_page)["findings"])


def test_multirowcard_isolated_from_single_value_kpi_card_peers():
    pages = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual("c1", "card", 24, 104, 296, 96, title_font_size=12, border_radius=12),
            _visual("c2", "card", 336, 104, 296, 96, title_font_size=12, border_radius=12),
            _visual("c3", "card", 648, 104, 296, 96, title_font_size=12, border_radius=12),
            _visual("c4", "card", 960, 104, 296, 96, title_font_size=12, border_radius=12),
            _visual("mrc1", "multiRowCard", 24, 468, 400, 228, title_font_size=14, border_radius=8),
        ],
    }]
    res = audit_spacing(pages)
    assert res["status"] == "clean"
    assert res["findings"] == []

    # Three multiRowCards with genuine inconsistency among themselves still flag.
    mrc_drift = [{
        "page": "p1", "width": 1280, "height": 720,
        "visuals": [
            _visual("m1", "multiRowCard", 24, 24, 380, 200, title_font_size=14),
            _visual("m2", "multiRowCard", 424, 24, 380, 200, title_font_size=14),
            _visual("m3", "multiRowCard", 824, 24, 380, 200, title_font_size=18),
        ],
    }]
    assert any(f["subtype"] == "inconsistent_title_font_size" for f in audit_spacing(mrc_drift)["findings"])


def test_textbox_bottom_edge_is_not_alignment_drift_but_top_edge_still_is():
    # Title frame bottom (92) vs slicer bottom (100): text ink is not the frame.
    noise = [{"page": "p1", "width": 1280, "height": 720, "visuals": [
        _visual("title", "textbox", 24, 24, 700, 68),
        _visual("slicer", "slicer", 1000, 40, 256, 60)]}]
    assert not [f for f in audit_spacing(noise)["findings"]
                if f["subtype"] == "edge_alignment_drift"]
    # Negative control: a 4px top-edge miss against a textbox is still reported.
    top = [{"page": "p1", "width": 1280, "height": 720, "visuals": [
        _visual("title", "textbox", 24, 24, 700, 68),
        _visual("slicer", "slicer", 1000, 28, 256, 60)]}]
    assert [f for f in audit_spacing(top)["findings"]
            if f["subtype"] == "edge_alignment_drift" and f["measured_discrepancy"]["edge"] == "top"]


def test_display_units_compare_only_same_kind_measures():
    formats = {"F.Revenue": "$#,0", "F.Cost": "$#,0", "F.Margin": "$#,0", "F.Rate": "0.0%", "F.Count": "#,0"}

    def card(vid, x, ref, units, precision):
        return _visual(vid, "card", x, 20, 200, 110, field_refs=[ref], display_units=units, precision=precision)

    mixed = [{"page": "p1", "width": 1280, "height": 720, "visuals": [
        card("rev", 20, "F.Revenue", 1e6, 1), card("rate", 240, "F.Rate", 1, 1),
        card("count", 460, "F.Count", 1, 0), card("cost", 680, "F.Cost", 1e6, 1)]}]
    found = {f["subtype"] for f in audit_spacing(mixed, measure_formats=formats)["findings"]}
    assert not found & {"inconsistent_display_units", "inconsistent_precision"}  # different kinds may differ

    same_kind = [{"page": "p1", "width": 1280, "height": 720, "visuals": [
        card("rev", 20, "F.Revenue", 1e6, 1), card("cost", 240, "F.Cost", 1e6, 1),
        card("margin", 460, "F.Margin", 1e3, 1)]}]
    found = [f for f in audit_spacing(same_kind, measure_formats=formats)["findings"]
             if f["subtype"] == "inconsistent_display_units"]
    assert [f["visual_id"] for f in found] == ["margin"]  # negative control: same-kind outlier still flagged
    assert not [f for f in audit_spacing(same_kind)["findings"]
                if f["subtype"] == "inconsistent_display_units"]  # unknown kind: not compared


def test_precision_compares_only_cards_shown_in_the_same_units():
    formats = {"F.Cost": "$#,0", "F.Margin": "$#,0", "F.PerShip": "$#,0", "F.Rev": "$#,0"}

    def card(vid, x, ref, units, precision):
        return _visual(vid, "card", x, 20, 200, 110, field_refs=[ref], display_units=units, precision=precision)

    def precision_flags(visuals):
        page = [{"page": "p1", "width": 1280, "height": 720, "visuals": visuals}]
        return [f["visual_id"] for f in audit_spacing(page, measure_formats=formats)["findings"]
                if f["subtype"] == "inconsistent_precision"]

    # $M totals at 2 decimals, a ~$40 per-shipment value at 0 decimals: sensible, not a finding.
    assert precision_flags([card("cost", 20, "F.Cost", 1e6, 2), card("margin", 240, "F.Margin", 1e6, 2),
                            card("ship", 460, "F.PerShip", 1, 0)]) == []
    # Negative control: same kind, same units, different decimals is still flagged.
    assert precision_flags([card("cost", 20, "F.Cost", 1e6, 2), card("margin", 240, "F.Margin", 1e6, 2),
                            card("rev", 460, "F.Rev", 1e6, 0)]) == ["rev"]
