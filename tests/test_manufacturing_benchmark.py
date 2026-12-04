"""Repeatable source-only benchmark controls; no Desktop or external vision."""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks" / "manufacturing"
GEN = BENCH / "generate_manufacturing.py"
SCORE = BENCH / "score_source.py"
REPORT = "Manufacturing Operations.Report"
MODEL = "Manufacturing Operations.SemanticModel"


def run(*args, expected=0):
    p = subprocess.run(
        [sys.executable, *map(str, args)], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert p.returncode == expected, p.stdout + p.stderr
    return json.loads(p.stdout)


@pytest.fixture(scope="module")
def subjects():
    # Keep Windows paths short, including nested PBIR visual.json paths.
    with tempfile.TemporaryDirectory(prefix="vqs-mfg-") as temp:
        base = Path(temp)
        for name, seed in (("a", 2604), ("b", 2604), ("c", 2605)):
            run(GEN, "--out", base / name, "--seed", seed)
        yield base


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def manifest(path):
    return read(path / "oracle" / "source-manifest.json")


def score(fixture, candidate):
    return run(SCORE, "--fixture", fixture, "--candidate", candidate)


def test_same_seed_reproducibility_and_data_isolation(subjects):
    a, b, c = (manifest(subjects / name) for name in ("a", "b", "c"))
    assert a == b
    assert a["changed_paths"] == c["changed_paths"]
    changed = [key for key, digest in a["seeded"].items() if c["seeded"][key] != digest]
    assert changed == [f"{MODEL}/definition/tables/Production.tmdl"]
    assert all("/visuals/" in key for key in a["changed_paths"])


def test_primary_clean_and_seeded_spacing_and_model(subjects):
    for name in ("clean", "seeded"):
        fixture = subjects / "a" / name
        run("-m", "vqs", "inventory", fixture / REPORT)
        cycles = run("-m", "vqs", "cycles", fixture / MODEL / "definition")
        assert cycles["acyclic"] is True
        assert cycles["tables"] == 4
        spacing = run("-m", "vqs", "spacing-audit", fixture / REPORT, expected=0 if name == "clean" else 1)
        assert spacing["finding_count"] == (0 if name == "clean" else 11)
        control = read(subjects / "a" / "oracle" / "ground-truth.json")["control_page"]
        assert not any(row["page_id"] == control for row in spacing["findings"])


def test_scorer_clean_and_seeded_controls(subjects):
    fixture = subjects / "a"
    for variant, expected in (("clean", "matches_clean_reference"), ("seeded", "unchanged_seed")):
        result = score(fixture, fixture / variant)
        assert result["mutation_counts"] == {expected: 14}
        assert result["visual_acceptance"] == "not_evaluated"
        assert not result["control_visual_changes"]
        assert not result["nonseeded_visual_changes"]
        assert not result["page_metadata_changes"]
        assert result["model_status"] == "source_bytes_match"


def test_scorer_reports_unintended_changes(subjects):
    fixture = subjects / "a"
    candidate = subjects / "d"
    shutil.copytree(fixture / "seeded", candidate)
    control = read(fixture / "oracle" / "ground-truth.json")["control_page"]
    page = candidate / REPORT / "definition" / "pages" / control
    visual = next(page.glob("visuals/*/visual.json"))
    visual.write_text(visual.read_text() + " ", encoding="utf-8")
    # JSON-equivalent formatting changes are not visual changes.
    assert not score(fixture, candidate)["control_visual_changes"]
    doc = read(visual)
    doc["position"]["x"] += 8
    visual.write_text(json.dumps(doc), encoding="utf-8")
    page_json = page / "page.json"
    page_json.write_text(page_json.read_text() + "\n", encoding="utf-8")
    model = candidate / MODEL / "definition" / "model.tmdl"
    model.write_text(model.read_text() + "\n", encoding="utf-8")
    result = score(fixture, candidate)
    assert result["control_visual_changes"]
    assert result["page_metadata_changes"]
    assert result["model_status"] == "changed_or_missing"


def test_scorer_rejects_tampered_reference_and_oracle(subjects):
    fixture = subjects / "b"
    reference = fixture / "clean"
    extra = reference / "unexpected.json"
    extra.write_text("{}", encoding="utf-8")
    cmd = [sys.executable, str(SCORE), "--fixture", str(fixture), "--candidate", str(fixture / "seeded")]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert p.returncode != 0 and "Reference file inventory mismatch" in p.stderr
    finally:
        extra.unlink()
    oracle = fixture / "oracle" / "ground-truth.json"
    original = oracle.read_bytes()
    doc = read(oracle)
    doc["defects"][0]["clean"] = -999
    oracle.write_text(json.dumps(doc), encoding="utf-8")
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert p.returncode != 0 and "Oracle disagrees with source" in p.stderr
    finally:
        oracle.write_bytes(original)


def test_generator_refuses_overwrite(subjects):
    before = manifest(subjects / "a")
    p = subprocess.run(
        [sys.executable, str(GEN), "--out", str(subjects / "a")], capture_output=True, text=True, check=False
    )
    assert p.returncode != 0 and "Refusing overwrite" in p.stderr
    assert manifest(subjects / "a") == before
