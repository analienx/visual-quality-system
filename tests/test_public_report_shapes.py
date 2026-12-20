"""Shapes seen in public PBIR projects: multi-model folders and Microsoft's bookmark index."""
import json
import shutil
from pathlib import Path

import pytest

from vqs.pbir import read_report_files
from vqs.powerbi.insights import _bookmark_facts
from vqs.source_paths import resolve_project_input

MINI = Path(__file__).parent / "powerbi/fixtures/mini_report"


def _model(root: Path, name: str) -> Path:
    d = root / f"{name}.SemanticModel" / "definition"
    d.mkdir(parents=True)
    (d / "model.tmdl").write_text("model Model\n", encoding="utf-8")
    return d


def _project(tmp_path: Path, name: str, by_path: str | None) -> Path:
    shutil.copytree(MINI, tmp_path / f"{name}.Report")
    ref = {"datasetReference": {"byPath": {"path": by_path}}} if by_path else {"datasetReference": {}}
    (tmp_path / f"{name}.Report" / "definition.pbir").write_text(json.dumps({"version": "4.0", **ref}),
                                                                 encoding="utf-8")
    (tmp_path / f"{name}.pbip").write_text(json.dumps({"version": "1.0", "artifacts": []}), encoding="utf-8")
    return tmp_path / f"{name}.pbip"


def test_multi_model_folder_uses_the_model_the_report_names(tmp_path):
    _model(tmp_path, "a")
    b = _model(tmp_path, "b")
    pbip = _project(tmp_path, "b", "../b.SemanticModel")
    report, model = resolve_project_input(str(pbip))
    assert Path(report).name == "b.Report" and Path(model) == b.resolve()


def test_multi_model_folder_without_a_named_model_still_refuses(tmp_path):
    _model(tmp_path, "a")
    _model(tmp_path, "b")
    pbip = _project(tmp_path, "r", None)
    with pytest.raises(ValueError, match="names none of them"):
        resolve_project_input(str(pbip))
    outside = tmp_path / "elsewhere"
    _model(outside, "c")
    pbip = _project(tmp_path, "s", "../elsewhere/c.SemanticModel")  # not one of this folder's models
    with pytest.raises(ValueError, match="names none of them"):
        resolve_project_input(str(pbip))


def _bookmarks(tmp_path: Path, index) -> Path:
    report = tmp_path / "R.Report"
    shutil.copytree(MINI, report)
    d = report / "definition" / "bookmarks"
    d.mkdir()
    (d / "bookmarks.json").write_text(json.dumps(index), encoding="utf-8")
    for b in ("b1", "b2"):
        (d / f"{b}.bookmark.json").write_text(json.dumps({"name": b, "displayName": b.upper()}),
                                              encoding="utf-8")
    return report


def test_microsoft_bookmark_index_items_are_read_with_string_children(tmp_path):
    report = _bookmarks(tmp_path, {"items": [{"name": "b1"},
                                             {"name": "g", "displayName": "View", "children": ["b2"]}]})
    found = read_report_files(report)
    assert not [i for i in found["issues"] if i["rule"].startswith("bookmark_index")]
    facts = {f["id"]: f for f in _bookmark_facts(found)[0]}
    assert facts["b2"]["group"] == "View"


@pytest.mark.parametrize("index", [{"items": "nope"}, {"other": []}, ["items"]])
def test_wrong_shaped_bookmark_index_blocks_without_crashing(tmp_path, index):
    found = read_report_files(_bookmarks(tmp_path, index))
    assert any(i["rule"] in ("bookmark_index_invalid", "bookmark_index_unreadable") for i in found["issues"])


def test_background_panel_is_not_an_overlap_but_real_overlaps_still_are():
    from vqs.xray import _check_overlaps_canvas
    panel, card, other = ("panel", 0, 0, 500, 300), ("card", 20, 20, 220, 80), ("tbl", 400, 200, 700, 400)
    def pairs(layers, rects=(panel, card, other)):
        return {(h["visual_a"], h["visual_b"]) for h in _check_overlaps_canvas(list(rects), layers)}
    # field-less panel behind a card it fully contains: background, not overlap
    assert ("panel", "card") not in pairs({"panel": (1, False), "card": (2, True), "tbl": (3, True)})
    # negative controls: a partial overlap stays; a field-less box ON TOP stays; a data visual behind stays
    assert ("panel", "tbl") in pairs({"panel": (1, False), "card": (2, True), "tbl": (3, True)})
    assert ("panel", "card") in pairs({"panel": (3, False), "card": (2, True), "tbl": (4, True)})
    assert ("panel", "card") in pairs({"panel": (1, True), "card": (2, True), "tbl": (3, True)})
    assert ("panel", "card") in pairs({})  # unknown layering is never assumed to be background


def test_section_breaks_are_not_compared_as_gutters():
    from vqs.visual.spacing_audit import _contiguous_gutter_chains
    gaps = [("a", "b", 12.0), ("b", "c", 266.0), ("c", "d", 12.0), ("d", "e", 24.0)]
    chains = [[g[2] for g in c] for c in _contiguous_gutter_chains(gaps, 64.0)]
    assert [12.0, 266.0] not in chains and [12.0, 24.0] in chains  # real 12 vs 24 drift still compared
    assert [[g[2] for g in c] for c in _contiguous_gutter_chains(gaps)] == [[12.0, 266.0, 12.0, 24.0]]
