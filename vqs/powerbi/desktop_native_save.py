"""Proof of an actual Windows native Save, without overriding read-only attestation.

A save operation is allowed ONLY on an explicit disposable PBIP within scratch.
The producer never changes PBIR/semantic files directly or touches other windows.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from vqs.powerbi.desktop_native_provenance import (
    MAX_SAVE_DURATION_SECONDS,
    SCHEMA,
    is_native_visual_json,
    is_registered_resource_json,
    metadata_source,
    snapshot,
    source_files,
    verify,
)
from vqs.powerbi.desktop_source import (
    _same_path,
    assert_physically_contained,
    local_semantic_model,
    project_artifacts,
)


def _bridge_state(project: Path, pid: int) -> bool:
    cli = shutil.which("powerbi-report-author")
    if cli is None:
        raise ValueError("Microsoft authoring CLI is unavailable")
    wrapper, report = project_artifacts(project)
    result = subprocess.run(
        [cli, "preview", str(wrapper), "--host", "desktop", "--status"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=45, check=False,
    )
    if result.returncode:
        raise ValueError("Desktop Bridge status failed")
    data = json.loads(result.stdout)["data"]
    reports = data.get("reports")
    if (data.get("state") != "ready" or not isinstance(reports, list)
            or len(reports) != 1 or str(reports[0].get("hostInstanceId")) != str(pid)
            or not _same_path(reports[0].get("folder"), report)):
        raise ValueError("Desktop Bridge registry has wrong PID/report or is not ready")
    dirty = data.get("details", {}).get("hasUnsavedChanges")
    if type(dirty) is not bool:
        raise ValueError("Desktop has no trustworthy saved-state flag")
    return dirty


def _os_process(project: Path, pid: int) -> float:
    if os.name != "nt":
        raise ValueError("native save requires Windows")
    if type(pid) is not int or pid <= 0:
        raise ValueError("invalid Desktop PID")
    from .os_process import windows_process

    try:
        proc = windows_process(pid)
    except OSError as exc:
        raise ValueError(f"OS Desktop process unavailable: {exc}") from exc
    launched = [c for c in proc["cmdline"][1:] if c.lower().endswith(".pbip")]
    if (proc["name"].lower() != "pbidesktop.exe" or len(launched) != 1
            or not _same_path(launched[0], project_artifacts(project)[0])):
        raise ValueError("OS process does not own exactly this PBIP")
    return proc["create_time"]


def save_and_witness(
    project: Path, pid: int, *, disposable_root: Path,
    invoke: Any = None,
    bridge: Any = None,
) -> dict[str, Any]:
    """Execute once on a disposable candidate; return verified source receipt.

    Optional callbacks are narrowly intended for adversarial unit-test fakes.
    """
    private = disposable_root.resolve(strict=True)
    resolved_project = assert_physically_contained(project, disposable_root, "disposable PBIP project")
    if resolved_project == private:
        raise ValueError("native Save requires explicit disposable child directory")
    project = resolved_project
    wrapper, report = project_artifacts(project)
    assert_physically_contained(wrapper, private, "PBIP wrapper")
    assert_physically_contained(report, private, ".Report directory")
    model, reference = local_semantic_model(project, report, wrapper)
    if reference != "byPath_source_checked" or model is None:
        raise ValueError("native Save requires local byPath semantic source")
    assert_physically_contained(model, private, ".SemanticModel directory")
    tracked_files = source_files(project)
    for tracked in tracked_files:
        assert_physically_contained(tracked, private, "tracked PBIP source")
    created = _os_process(project, pid)
    read_bridge = bridge if bridge is not None else _bridge_state
    if read_bridge(project, pid) is not True:
        raise ValueError("expected one ready unsaved disposable Desktop candidate")
    pre = snapshot(project)
    original_metadata = metadata_source(project)
    # Capture exact bytes before the witnessed UIA Save, so Desktop's pure
    # JSON reserialization can be proven byte-originated and value-identical.
    # Never accept a changed visual using only hashes claimed after Save.
    visual_json_before = {
        rel: file.read_bytes().decode("utf-8")
        for file in tracked_files
        if is_native_visual_json(rel := file.relative_to(project).as_posix())
    }
    registered_resource_json_before = {
        rel: file.read_bytes().decode("utf-8")
        for file in tracked_files
        if is_registered_resource_json(rel := file.relative_to(project).as_posix())
    }
    model_tmdl_before = {
        file.relative_to(project).as_posix(): file.read_bytes().decode("utf-8")
        for file in tracked_files
        if file == model / "definition" / "model.tmdl"
    }
    if any(float(entry["mtime_ns"]) / 1e9 > created + 1 for entry in pre.values()):
        raise ValueError("source already changed after launch before native Save")
    ps_script = (Path(__file__).resolve().parents[2]
                 / "scripts" / "windows" / "desktop_native_save_uia.ps1")
    if not ps_script.is_file():
        raise ValueError("native UIA save adapter missing")
    if invoke is None:
        shell = shutil.which("powershell.exe")
        if not shell:
            raise ValueError("native Windows UIA command unavailable")
        operation = subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-File", str(ps_script),
             "-DesktopProcessId", str(pid), "-ExpectedPbip", str(wrapper),
             "-DisposableRoot", str(private)],
            capture_output=True, text=True, check=False, timeout=40,
            encoding="utf-8-sig",
        )
        if operation.returncode:
            raise ValueError("native Save button refused or failed: "
                             + operation.stderr[-500:])
        control = json.loads(operation.stdout)
    else:
        control = invoke(pid, str(wrapper), str(private))
    if not isinstance(control, dict):
        raise TypeError("no native UIA Save control receipt")
    if control.get("schema") != "vqs.native-desktop-save-ui-control/1":
        raise ValueError("UIA control proof schema missing")
    start = control.get("action_epoch")
    if type(start) not in (int, float) or not math.isfinite(start):
        raise ValueError("native Save action time invalid")
    save_deadline = float(start) + MAX_SAVE_DURATION_SECONDS
    for _ in range(20):
        # Native Save briefly drops Desktop Bridge readiness during a model/
        # report flush. Retry status reads only: NEVER invoke Save twice.
        if time.time() > save_deadline:
            raise ValueError("Desktop Save exceeded maximum bounded duration")
        try:
            saved_now = read_bridge(project, pid) is False
        except (OSError, ValueError, KeyError, TypeError):
            saved_now = False
        if saved_now:
            break
        remaining = save_deadline - time.time()
        if remaining <= 0:
            raise ValueError("Desktop Save exceeded maximum bounded duration")
        time.sleep(min(.75, remaining))
    else:
        raise ValueError("Desktop never confirmed saved state after native Save")
    end = time.time()
    if end - float(start) > MAX_SAVE_DURATION_SECONDS:
        raise ValueError("Desktop Save exceeded maximum bounded duration")
    time.sleep(.6)
    after = snapshot(project)
    metadata_after = metadata_source(project)
    if snapshot(project) != after or read_bridge(project, pid) is not False:
        raise ValueError("source/Bridge not stable after native Save")
    if _os_process(project, pid) != created:
        raise ValueError("Desktop PID recycled during native Save")
    witness: dict[str, Any] = {
        "schema": SCHEMA,
        "desktop_pid": pid,
        "pbip": str(wrapper.resolve()),
        "report": str(report.resolve()),
        "model": str(model.resolve()),
        "process_created": created,
        "native_save_control": {
            "method": control.get("method"),
            "automation_id": control.get("automation_id"),
            "button": control.get("button"),
            "window": control.get("window"),
            "pid": control.get("pid"),
        },
        "save_start_epoch": start,
        "saved_observed_epoch": end,
        "unsaved_before": True,
        "unsaved_after": False,
        "manifest_before": pre,
        "manifest_after": after,
        "metadata_before": original_metadata,
        "metadata_after": metadata_after,
        "visual_json_before": visual_json_before,
        "registered_resource_json_before": registered_resource_json_before,
        "model_tmdl_before": model_tmdl_before,
        "independent_g2_g4_g6": "blocked",
    }
    passed, reason, detail = verify(project, pid, created, witness)
    witness["native_saved_source_verified"] = passed
    witness["verification_reason"] = reason
    witness["verification_details"] = detail
    return witness
