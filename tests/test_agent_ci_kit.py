"""Consumer action: immutable source, exact revisions, safe paths and annotations."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "contoso-retail"
ACTION = (ROOT / "action.yml").read_text(encoding="utf-8")
SPEC = importlib.util.spec_from_file_location(
    "consumer_gate", ROOT / "scripts" / "consumer_gate.py")
assert SPEC and SPEC.loader
consumer_gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(consumer_gate)


def _run_gate(head: Path, base: Path, tmp_path: Path) -> tuple[int, dict]:
    result = tmp_path / "gate.json"
    sarif = tmp_path / "gate.sarif"
    completed = subprocess.run(
        [sys.executable, "-m", "vqs", "gate", str(head / "Contoso Retail.pbip"),
         "--baseline", str(base / "Contoso Retail.pbip"), "--out", str(result),
         "--sarif", str(sarif), "--sarif-root", str(head)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False,
    )
    document = json.loads(result.read_text(encoding="utf-8"))
    document["_sarif"] = json.loads(sarif.read_text(encoding="utf-8"))
    return completed.returncode, document


def _copies(tmp_path: Path) -> tuple[Path, Path]:
    base, head = tmp_path / "base", tmp_path / "head"
    shutil.copytree(EXAMPLE, base)
    shutil.copytree(EXAMPLE, head)
    return base, head


def test_composite_action_is_read_only_and_installs_its_reviewed_checkout() -> None:
    workflow = (ROOT / "examples" / "ci" / "powerbi-quality.yml").read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in workflow
    assert "pull_request:" in workflow
    assert "REVIEWED_VQS_COMMIT" in workflow
    assert "REPLACE_WITH" not in workflow
    assert 'pip install "$GITHUB_ACTION_PATH"' in ACTION
    assert "--no-build-isolation" not in ACTION
    assert "python -I -m vqs gate" in ACTION
    assert 'mktemp -d "$RUNNER_TEMP/vqs-gate.XXXXXX"' in ACTION
    assert "git+https://" not in ACTION
    assert "github.event.pull_request.head.sha" not in ACTION  # parsed as event data, then attested
    assert "actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683" in ACTION


def test_validate_uses_exact_event_shas_and_defaults_base_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {
        "head": {"sha": "a" * 40, "repo": {"full_name": "fork/repo"}},
        "base": {"sha": "b" * 40, "repo": {"full_name": "owner/repo"}}}}), encoding="utf-8")
    output = tmp_path / "output"
    monkeypatch.setenv("VQS_REPORT_PATH", "reports/Sales.pbip")
    monkeypatch.setenv("VQS_BASE_REPORT_PATH", "")
    consumer_gate.validate(event, output)
    assert output.read_text(encoding="utf-8").splitlines() == [
        "head_sha=" + "a" * 40, "base_sha=" + "b" * 40,
        "head_repository=fork/repo", "base_repository=owner/repo",
        "report_path=reports/Sales.pbip", "base_report_path=reports/Sales.pbip"]


@pytest.mark.parametrize("path", ["../outside.pbip", "reports/../../outside.pbip", "/x.pbip", r"x\y.pbip"])
def test_validate_rejects_report_path_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str,
) -> None:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {
        "head": {"sha": "a" * 40, "repo": {"full_name": "fork/repo"}},
        "base": {"sha": "b" * 40, "repo": {"full_name": "owner/repo"}}}}), encoding="utf-8")
    monkeypatch.setenv("VQS_REPORT_PATH", path)
    monkeypatch.setenv("VQS_BASE_REPORT_PATH", "")
    with pytest.raises(SystemExit, match="within|POSIX"):
        consumer_gate.validate(event, tmp_path / "output")


def test_physical_symlink_escape_is_rejected(tmp_path: Path) -> None:
    root, outside = tmp_path / "repo", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    try:
        (root / "report.pbip").symlink_to(outside / "report.pbip")
    except OSError:
        pytest.skip("symlink creation unavailable")
    (outside / "report.pbip").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="outside"):
        consumer_gate._contained(root, "report.pbip", "report")


def test_missing_baseline_blocks(tmp_path: Path) -> None:
    base, head = _copies(tmp_path)
    (base / "Contoso Retail.pbip").unlink()
    code, result = _run_gate(head, base, tmp_path)
    assert code == 2
    assert result["verdict"] == "blocked"
    assert "baseline" in result["reason"]


def test_unrelated_file_does_not_fail_gate(tmp_path: Path) -> None:
    base, head = _copies(tmp_path)
    (head / "README.txt").write_text("unrelated\n", encoding="utf-8")
    code, result = _run_gate(head, base, tmp_path)
    assert code == 0
    assert result["verdict"] == "pass"
    assert result["counts"]["new"] == 0


def test_changed_geometry_fails_and_annotation_uses_changed_line(tmp_path: Path) -> None:
    base, head = _copies(tmp_path)
    visual = next(head.rglob("visuals/card-units/visual.json"))
    document = json.loads(visual.read_text(encoding="utf-8-sig"))
    document = {"unrelated": "changed first", **document}
    document["position"]["x"] = -1000
    visual.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    code, result = _run_gate(head, base, tmp_path)
    assert code == 1
    assert result["verdict"] == "fail"
    sarif_results = result["_sarif"]["runs"][0]["results"]
    geometry_result = next(entry for entry in sarif_results
                           if entry["ruleId"] == "layout.visuals_within_page")
    assert geometry_result["baselineState"] in ("new", "updated")
    assert geometry_result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"].endswith(
        "visuals/card-units/visual.json")
    lines = consumer_gate.annotations(
        result, head, base, "Contoso Retail.Report", "Contoso Retail.Report")
    geometry = next(line for line in lines if "layout.visuals_within_page" in line)
    assert "file=Contoso Retail.Report/" in geometry
    annotated_line = int(geometry.split(",line=", 1)[1].split(",", 1)[0])
    assert '"x": -1000' in visual.read_text(encoding="utf-8").splitlines()[annotated_line - 1]


def test_renamed_pbip_maps_annotation_to_canonical_report(tmp_path: Path) -> None:
    base, head = _copies(tmp_path)
    (base / "Contoso Retail.pbip").rename(base / "old.pbip")
    (base / "Contoso Retail.Report").rename(base / "old.Report")
    (head / "Contoso Retail.pbip").rename(head / "new.pbip")
    (head / "Contoso Retail.Report").rename(head / "new.Report")
    visual = next((head / "new.Report").rglob("visuals/card-units/visual.json"))
    document = json.loads(visual.read_text(encoding="utf-8-sig"))
    document["position"]["x"] = -1000
    visual.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    result = {"verdict": "fail", "new": [{
        "check": "layout.visuals_within_page", "message": "changed", "status": "fail",
        "page": "d9bc3b8f90439bcc", "visual": "card-units"}]}
    lines = consumer_gate.annotations(result, head, base, "new.pbip", "old.pbip")
    assert len(lines) == 1
    assert "file=new.Report/definition/pages/d9bc3b8f90439bcc/visuals/card-units/visual.json" in lines[0]
    assert ",line=" in lines[0]


def test_direct_report_blocks_model_bypath_outside_checkout(tmp_path: Path) -> None:
    root, outside = tmp_path / "repo", tmp_path / "outside.SemanticModel"
    report = root / "Sales.Report"
    (report / "definition" / "pages").mkdir(parents=True)
    (outside / "definition").mkdir(parents=True)
    (report / "definition.pbir").write_text(json.dumps({
        "datasetReference": {"byPath": {"path": "../../outside.SemanticModel"}}}),
        encoding="utf-8")
    with pytest.raises(SystemExit, match="model byPath resolves outside"):
        consumer_gate._project_sources(root, "Sales.Report", "head report")


def test_malformed_gate_result_is_one_blocked_annotation(tmp_path: Path) -> None:
    assert consumer_gate.annotations({"verdict": "fail", "new": ["wrong"]},
                                     tmp_path, tmp_path, "x", "x") == [
        "::error title=vqs.gate.blocked::gate result missing or malformed"]


def test_geometry_annotation_refuses_uncontained_visual_id(tmp_path: Path) -> None:
    result = {"verdict": "fail", "new": [{
        "check": "layout.visuals_within_page", "message": "invalid selector",
        "page": "P1", "visual": "../outside"}]}
    assert consumer_gate.annotations(result, tmp_path, tmp_path, "x", "x") == [
        "::error title=vqs.gate.blocked::gate result missing or malformed"]


def test_source_tree_builds_with_isolated_wheel_initialization(tmp_path: Path) -> None:
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    completed = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(wheel_dir), str(ROOT)],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert len(list(wheel_dir.glob("visual_quality_system-*.whl"))) == 1
