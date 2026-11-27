"""Private v2 result commit and evidence controls with fictional inputs."""
import json
import os
import shutil
from pathlib import Path

import pytest

from vqs import result_store, run_store
from vqs.coordinator import run_workflow
from vqs.pipeline import run_status_report
from vqs.result_store import ReceiptError, canonical, read_result

FIXTURES = Path(__file__).parent / "powerbi" / "fixtures"
MODEL = Path(__file__).resolve().parents[1] / "examples" / "contoso-retail"
FACTS = {"rules": {"layout.no_visual_overlap": {"visuals": []}}}


def _run(root, run_id="parent", **kwargs):
    return run_workflow(run_root=str(root), run_id=run_id, **(kwargs or {"facts": FACTS}))


def _read(path):
    return json.loads(path.read_bytes())


def _replace_result(path, raw):
    """Rehash the enclosing receipt so malformed payloads reach the reader."""
    manifest_path = path / "manifest.json"
    manifest = _read(manifest_path)
    manifest["artifacts"]["result"]["sha256"] = run_store.digest_bytes(raw)
    (path / "result.json").write_bytes(raw)
    events = run_store.read_events(path)
    events[-1]["result_sha256"] = manifest["artifacts"]["result"]["sha256"]
    log_bytes = b"".join(canonical(event) for event in events)
    (path / "events.jsonl").write_bytes(log_bytes)
    manifest["events_sha256"] = run_store.digest_bytes(log_bytes)
    del manifest["sealed_sha256"]
    manifest["sealed_sha256"] = run_store.digest_bytes(canonical(manifest))
    manifest_path.write_bytes(canonical(manifest))


def test_terminal_receipt_matches_return_and_child(tmp_path):
    returned = _run(tmp_path)
    path = tmp_path / "parent"
    receipt = read_result(path, current=True)
    ref = returned.pop("result_ref")
    raw = (path / "result.json").read_bytes()
    assert returned == receipt["envelope"]
    assert raw == canonical(receipt)
    assert ref == {"schema": result_store.RESULT, "run_id": "parent", "path": "result.json",
                   "sha256": run_store.digest_bytes(raw)}
    assert receipt["identities"]["run_start"]["status"] == "inapplicable"
    [child] = receipt["child_runs"]
    assert child["stage"] == "review"
    assert child["manifest_sha256"] == run_store.digest_bytes(
        (tmp_path / child["run_id"] / "manifest.json").read_bytes())
    manifest = _read(path / "manifest.json")
    terminal = run_store.read_events(path)[-1]
    assert terminal == {
        "kind": manifest["status"],
        "verdict": returned["verdict"],
        "result_sha256": ref["sha256"],
        "stages_sha256": manifest["artifacts"]["stages"]["sha256"],
        "child_runs_sha256": run_store.digest_bytes(canonical([child])),
    }
    assert run_status_report(str(tmp_path), "parent")["verdict"] == returned["verdict"]


@pytest.mark.parametrize("step", ["result.json", "stages.json", "terminal", "manifest.json"])
def test_crash_points_and_fresh_recovery(tmp_path, monkeypatch, step):
    class Crash(BaseException):
        pass

    atomic, append = result_store._atomic, run_store.append_event

    def crash_file(path, raw):
        atomic(path, raw)
        if path.name == step:
            raise Crash

    def crash_event(path, event):
        append(path, event)
        if step == "terminal" and event["kind"] in run_store.TERMINAL_EVENTS and path.name == "parent":
            raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(result_store, "_atomic", crash_file)
        patch.setattr(run_store, "append_event", crash_event)
        with pytest.raises(Crash):
            _run(tmp_path)
    path = tmp_path / "parent"
    recorded = {item.name: item.read_bytes() for item in path.iterdir()}
    if step == "manifest.json":
        assert read_result(path)["envelope"]["run_id"] == "parent"
    else:
        assert run_store.run_status(path) == "blocked"
        with pytest.raises(ReceiptError):
            read_result(path)
        assert _run(tmp_path)["verdict"] == "blocked"
        recovered = _run(tmp_path, "recovery", facts=FACTS, resume_from="parent")
        assert recovered["result_ref"]["run_id"] == "recovery"
        receipt = read_result(tmp_path / "recovery")
        assert [row["run_id"] for row in receipt["child_runs"]] == ["recovery-review"]
        assert _read(tmp_path / "recovery" / "manifest.json")["resumed_from"] == "parent"
    assert {item.name: item.read_bytes() for item in path.iterdir()} == recorded


@pytest.mark.parametrize("damage", ["duplicate", "nan", "deep", "shape", "oversized",
                                   "child", "subjects", "stages", "log", "version"])
def test_receipt_tampering_blocks(tmp_path, damage, monkeypatch):
    _run(tmp_path)
    path = tmp_path / "parent"
    result_path = path / "result.json"
    if damage == "duplicate":
        _replace_result(path, b'{"schema":"duplicate",' + result_path.read_bytes()[1:])
    elif damage == "nan":
        _replace_result(path, b'{"nonfinite":NaN}')
    elif damage == "deep":
        _replace_result(path, b"[" * 65 + b"null" + b"]" * 65)
    elif damage == "shape":
        result = _read(result_path)
        result["envelope"]["stages"][0]["status"] = []
        _replace_result(path, canonical(result))
    elif damage == "oversized":
        monkeypatch.setattr(result_store, "JSON_LIMIT", result_path.stat().st_size - 1)
    elif damage == "child":
        child = tmp_path / "parent-review" / "manifest.json"
        child.write_bytes(child.read_bytes() + b"\n")
        assert run_store.verify_seal(child.parent) == []
    elif damage == "subjects":
        result = _read(result_path)
        result["identities"]["run_start"]["source_sha256"] = "a" * 64
        _replace_result(path, canonical(result))
    elif damage == "stages":
        (path / "stages.json").write_bytes(b"[]\n")
    elif damage == "log":
        with (path / "events.jsonl").open("ab") as stream:
            stream.write(b'{"kind":"completed"}\n')
    elif damage == "version":
        manifest_path = path / "manifest.json"
        manifest = _read(manifest_path)
        manifest["schema"] = "vqs.run-manifest/3"
        manifest_path.write_bytes(canonical(manifest))
    with pytest.raises(ReceiptError):
        read_result(path)
    assert run_store.run_status(path) == "blocked"
    assert run_status_report(str(tmp_path), "parent")["verdict"] == "blocked"


def test_legacy_manifest_is_only_stage_evidence(tmp_path):
    path = run_store.create_run(tmp_path, "legacy", {"pipeline": "vqs.run/1"})
    run_store.append_event(path, {"kind": "completed", "verdict": "pass"})
    run_store.seal_run(path, "completed")
    assert run_store.verify_seal(path) == []
    with pytest.raises(ReceiptError):
        read_result(path)


def test_parent_lease_conflict_does_not_release_other_writer(tmp_path):
    locks = tmp_path / ".coordinator-leases"
    assert run_store.claim_artifact(locks, "parent", "another-owner")
    assert _run(tmp_path)["verdict"] == "blocked"
    assert not (tmp_path / "parent").exists()
    assert run_store.release_artifact(locks, "parent", "another-owner")


def test_linked_model_receipt_keeps_history_and_detects_current_drift(tmp_path):
    project = tmp_path / "fictional"
    shutil.copytree(MODEL, project)
    report = project / "Contoso Retail.Report"
    model = project / "Contoso Retail.SemanticModel"
    runs = tmp_path / "runs"
    returned = _run(runs, report_dir=str(report), model_dir=str(model))
    assert "result_ref" in returned
    path = runs / "parent"
    receipt = read_result(path, current=True)
    start = receipt["identities"]["run_start"]
    assert start["status"] == "verified"
    assert start["model_sha256"] == receipt["child_runs"][0]["bindings"]["model_sha256"]
    tmdl = next(model.rglob("*.tmdl"))
    tmdl.write_bytes(tmdl.read_bytes() + b"\n")
    assert read_result(path) == receipt
    with pytest.raises(ReceiptError, match="current source or model"):
        read_result(path, current=True)
    resumed = _run(runs, "fresh", report_dir=str(report), model_dir=str(model), resume_from="parent")
    assert resumed["verdict"] == "blocked"
    assert "provenance changed" in resumed["blocked_reasons"][0]


def test_repair_receipt_records_observed_edits_and_survives_moved_subject(tmp_path):
    report = tmp_path / "Overlap.Report"
    shutil.copytree(FIXTURES / "mini_report", report)
    target = report / "definition" / "pages" / "P1" / "visuals" / "slicerb" / "visual.json"
    original = _read(target)
    original["position"]["x"] = 900
    target.write_bytes(canonical(original))
    runs = tmp_path / "runs"
    result = _run(runs, report_dir=str(report), mode="repair", authoring_backend="direct")
    assert "result_ref" in result
    path = runs / "parent"
    receipt = read_result(path, current=True)
    assert [row["stage"] for row in receipt["child_runs"]] == ["remeasure", "repair", "review"]
    assert receipt["changes"]["verification"] == "verified"
    [changed] = receipt["changes"]["files"]
    assert changed["path"] == target.relative_to(report).as_posix()
    assert changed["json_changes"] == [{"pointer": "/position/x", "before": {"present": True, "value": 900},
                                        "after": {"present": True, "value": 944}}]
    report.rename(tmp_path / "Moved.Report")
    assert read_result(path) == receipt
    with pytest.raises(ReceiptError):
        read_result(path, current=True)


def test_observed_tree_detects_null_pointer_and_refuses_other_differences(tmp_path):
    before, after = tmp_path / "original", tmp_path / "candidate"
    before.mkdir()
    after.mkdir()
    (before / "sample.json").write_bytes(canonical({"the/~key": None}))
    (after / "sample.json").write_bytes(canonical({"new": None}))
    changes, _, _ = result_store._observe_diff(before, after)
    assert changes[0]["json_changes"] == [
        {"pointer": "/new", "before": {"present": False}, "after": {"present": True, "value": None}},
        {"pointer": "/the~1~0key", "before": {"present": True, "value": None}, "after": {"present": False}},
    ]
    (after / "sample.json").write_bytes(b"[] malformed")
    with pytest.raises(ReceiptError, match="unreadable receipt JSON"):
        result_store._observe_diff(before, after)
    try:
        os.link(before / "sample.json", after / "hardlink.json")
    except OSError:
        pytest.skip("filesystem does not support hardlinks")
    with pytest.raises(ReceiptError, match="unshared file"):
        result_store._observe_diff(before, after)


@pytest.mark.parametrize("suffix", [".json", ".png"])
def test_observed_diff_rejects_oversized_file_before_reading(tmp_path, monkeypatch, suffix):
    before, after = tmp_path / "original", tmp_path / "candidate"
    before.mkdir()
    after.mkdir()
    changed = after / ("large" + suffix)
    changed.write_bytes(b"x" * 33)
    monkeypatch.setattr(result_store, "DIFF_FILE_LIMIT", 32)

    def unexpected_open(*args, **kwargs):
        pytest.fail("oversized file was opened")

    monkeypatch.setattr(Path, "open", unexpected_open)
    with pytest.raises(ReceiptError, match="size limit exceeded"):
        result_store._observe_diff(before, after)


def test_observed_diff_limits_total_input_across_both_trees(tmp_path, monkeypatch):
    before, after = tmp_path / "original", tmp_path / "candidate"
    before.mkdir()
    after.mkdir()
    original, changed = before / "asset.png", after / "asset.png"
    original.write_bytes(b"a" * 16)
    changed.write_bytes(b"b" * 16)
    monkeypatch.setattr(result_store, "DIFF_FILE_LIMIT", 16)
    total = 2 * (len(original.name.encode("utf-8")) + 2 + 16)
    monkeypatch.setattr(result_store, "DIFF_TOTAL_LIMIT", total)
    files, _, _ = result_store._observe_diff(before, after)
    assert [file["path"] for file in files] == ["asset.png"]
    monkeypatch.setattr(result_store, "DIFF_TOTAL_LIMIT", total - 1)
    with pytest.raises(ReceiptError, match="size limit exceeded"):
        result_store._observe_diff(before, after)


@pytest.mark.parametrize(("limit", "error"), [("DIFF_ENTRY_LIMIT", "entry limit"),
                                             ("DIFF_PATH_LIMIT", "path size limit"),
                                             ("DIFF_TOTAL_LIMIT", "input size limit")])
def test_empty_files_still_consume_inventory_budget(tmp_path, monkeypatch, limit, error):
    before, after = tmp_path / "original", tmp_path / "candidate"
    before.mkdir()
    after.mkdir()
    (before / "seed.png").touch()
    (after / "seed.png").touch()
    (after / "additional.png").touch()
    monkeypatch.setattr(result_store, limit, 2)
    with pytest.raises(ReceiptError, match=error):
        result_store._observe_diff(before, after)
