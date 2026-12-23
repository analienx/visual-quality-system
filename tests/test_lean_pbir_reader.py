"""The PBIR reader parses and hashes one physical read per metadata document."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from tests.helpers.small_report import _make_pbip
from vqs.pbir import read_report_files


def _make_defective_spacing_report(tmp_path: Path) -> Path:
    report = _make_pbip(tmp_path, pages=("p1", "p2", "p3"))
    p1_visuals = report / "definition" / "pages" / "p1" / "visuals"
    (p1_visuals / "v1" / "visual.json").unlink()
    (p1_visuals / "v1").rmdir()
    specs = [
        ("c1", "card", 20, 20, 180, 100),
        ("c2", "card", 204, 20, 180, 112),  # 4px tight gutter + 12px height drift
        ("c3", "card", 440, 20, 180, 100),  # 56px uneven gutter (anchor right=620)
        ("ch1", "clusteredColumnChart", 24, 150, 596, 300),  # 4px left-edge drift from c1 (x=20)
    ]
    for vid, vtype, x, y, w, h in specs:
        vdir = p1_visuals / vid
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "visual.json").write_text(json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
            "name": vid,
            "position": {"x": x, "y": y, "width": w, "height": h, "z": 1},
            "visual": {"visualType": vtype, "objects": {}, "visualContainerObjects": {}},
        }), encoding="utf-8")
    return report




@pytest.mark.parametrize("legacy", [False, True])
def test_inventory_reads_each_report_file_once(tmp_path, monkeypatch, legacy):
    report = _make_defective_spacing_report(tmp_path)
    canonical = report / "definition/pages/pages.json"
    if legacy:
        canonical.rename(report / "definition/pages.json")
    resource = report / "StaticResources/RegisteredResources/opaque.bin"
    resource.parent.mkdir(parents=True, exist_ok=True)
    resource.write_bytes(b"\x00\xffopaque")
    expected = {p.relative_to(report).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in report.rglob("*") if p.is_file()}
    real = Path.open
    reads = Counter()

    def counted(path, mode="r", *args, **kwargs):
        if path.is_relative_to(report) and "r" in mode:
            reads[path.relative_to(report).as_posix()] += 1
        return real(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counted)
    found = read_report_files(report)
    assert found["files"] == expected
    assert set(reads) == set(expected)
    assert set(reads.values()) == {1}, reads
    assert found["order"] == ["p1", "p2", "p3"]
    assert len(found["visuals"]) == 6


def test_parsed_document_and_inventory_hash_are_same_bytes(tmp_path, monkeypatch):
    report = _make_defective_spacing_report(tmp_path)
    path = report / "definition/pages/p1/visuals/c1/visual.json"
    rel = path.relative_to(report).as_posix()
    before = path.read_bytes()
    after = json.loads(before)
    after["position"]["x"] += 12
    real = Path.read_bytes
    changed = False

    def mutate(p):
        nonlocal changed
        result = real(p)
        if p == path and not changed:
            changed = True
            path.write_text(json.dumps(after), encoding="utf-8")
        return result

    monkeypatch.setattr(Path, "read_bytes", mutate)
    found = read_report_files(report)
    assert changed
    assert found["files"][rel] == hashlib.sha256(before).hexdigest()
    assert found["visuals"][("p1", "c1")] == json.loads(before)
    assert json.loads(real(path)) == after


def test_invalid_metadata_keeps_raw_digest_and_explicit_issue(tmp_path):
    report = _make_defective_spacing_report(tmp_path)
    path = report / "definition/pages/p1/visuals/c1/visual.json"
    raw = b"\xef\xbb\xbf{\r\n broken"
    path.write_bytes(raw)
    found = read_report_files(report)
    assert found["files"][path.relative_to(report).as_posix()] == hashlib.sha256(raw).hexdigest()
    assert ("p1", "c1") not in found["visuals"]
    assert any(i["rule"] == "visual_doc_unreadable" and i["visual"] == "c1"
               for i in found["issues"])


def test_unreadable_metadata_is_not_retried_or_hash_fabricated(tmp_path, monkeypatch):
    report = _make_defective_spacing_report(tmp_path)
    path = report / "definition/pages/p1/visuals/c1/visual.json"
    real = Path.read_bytes
    calls = 0

    def refuse(p):
        nonlocal calls
        if p == path:
            calls += 1
            if calls == 1:
                raise PermissionError("test refusal")
        return real(p)

    monkeypatch.setattr(Path, "read_bytes", refuse)
    found = read_report_files(report)
    assert calls == 1
    assert found["files"][path.relative_to(report).as_posix()] is None
    assert ("p1", "c1") not in found["visuals"]
    assert any(i["rule"] == "visual_doc_unreadable" and i["visual"] == "c1"
               for i in found["issues"])
