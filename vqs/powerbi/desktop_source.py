"""Fail-closed read-only identity attestation for an already-open Desktop PBIP.

An OS process command line alone proves which project was *launched*, not
which report is currently loaded. Require agreement from the Desktop Bridge
host registry, saved state, process age and current report file timestamps.
This is G0 source evidence, not visual G2 or interaction G4 approval.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

SCHEMA = "vqs.desktop-loaded-source-attestation/1"


def is_link_or_junction(path: Path) -> bool:
    """Detect POSIX symlinks AND Windows NTFS junctions / reparse points."""
    if path.is_symlink():
        return True
    if hasattr(os.path, "isjunction") and os.path.isjunction(path):
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse and (getattr(st, "st_file_attributes", 0) & reparse))


def assert_physically_contained(path: Path, root: Path, label: str) -> Path:
    """Verify path and every directory hop from root have no symlinks/junctions and stay in root."""
    root_resolved = root.resolve(strict=True)
    if is_link_or_junction(root):
        raise ValueError(f"{label} root is a symlink or junction")
    # Walk from path upward until reaching root (lexically) checking every hop for links/junctions.
    candidate = Path(os.path.abspath(str(path)))
    root_abs = Path(os.path.abspath(str(root)))
    if not candidate.is_relative_to(root_abs):
        raise ValueError(f"{label} escapes {root_resolved}")
    probe = candidate
    while True:
        if is_link_or_junction(probe):
            raise ValueError(f"{label} traverses a symlink or NTFS junction")
        if probe == root_abs:
            break
        probe = probe.parent
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(root_resolved):
        raise ValueError(f"{label} resolves outside physical root")
    return resolved


def strict_local_model_attested(evidence: Mapping[str, Any]) -> bool:
    """G1/G4 strict local model evidence needs a declared byPath source.

    A Desktop Bridge report/window attestation may legitimately pass
    for a remote byConnection or a legacy source. That proves the loaded
    *report*, not the local semantic model the DAX/UIA receipt purports
    to compare against. Keep these two levels of proof distinct.
    """
    return (evidence.get("loaded_file_attested") is True
            and evidence.get("local_model_definition_checked") is True
            and evidence.get("local_model_reference") == "byPath_source_checked")


def _same_path(left: object, right: Path) -> bool:
    if not isinstance(left, str) or not left.strip():
        return False
    try:
        lhs = os.path.normcase(str(Path(left).resolve(strict=True)))
        rhs = os.path.normcase(str(right.resolve(strict=True)))
        return lhs == rhs
    except (OSError, ValueError, RuntimeError):
        return False


def project_artifacts(project: Path) -> tuple[Path, Path]:
    """Return absolute paths to one physical PBIP wrapper and its matching .Report."""
    project = Path(project)
    if not project.is_dir() or is_link_or_junction(project):
        raise ValueError("PBIP project directory missing or symlinked")
    project_resolved = project.resolve(strict=True)
    wrappers = list(project_resolved.glob("*.pbip"))
    if len(wrappers) != 1:
        raise ValueError("project must contain exactly one PBIP wrapper")
    wrapper = wrappers[0]
    report = project_resolved / (wrapper.stem + ".Report")
    if (not wrapper.is_file() or not report.is_dir()
            or is_link_or_junction(wrapper) or is_link_or_junction(report)):
        raise ValueError("matching local PBIP/Report pair missing or symlinked")
    if (wrapper.resolve(strict=True).parent != project_resolved
            or report.resolve(strict=True).parent != project_resolved):
        raise ValueError("PBIP wrapper or .Report resolves outside project directory")
    return wrapper, report


def local_semantic_model(project: Path, report: Path, wrapper: Path) -> tuple[Path | None, str]:
    """Follow the *declared* PBIR byPath model, never guess an unrelated model."""
    reference = report / "definition.pbir"
    if is_link_or_junction(reference):
        raise ValueError("report dataset reference is symlinked")
    if not reference.is_file():
        legacy = project / (wrapper.stem + ".SemanticModel")
        if is_link_or_junction(legacy):
            raise ValueError("legacy semantic model is symlinked")
        return (legacy if legacy.is_dir() else None), "legacy_unverified_reference"
    try:
        info = json.loads(reference.read_text(encoding="utf-8-sig"))
        dataset = info["datasetReference"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError("report dataset reference unreadable") from exc
    if not isinstance(dataset, dict):
        raise TypeError("report dataset reference is not an object")
    if "byConnection" in dataset and "byPath" not in dataset:
        return None, "byConnection_not_locally_verified"
    path = dataset.get("byPath")
    if not isinstance(path, dict) or not isinstance(path.get("path"), str):
        raise TypeError("local dataset reference missing byPath")
    value = path["path"].replace("\\", "/")
    if not value.strip() or value.startswith("/") or ":" in value:
        raise ValueError("invalid or absolute byPath dataset reference")
    target = report.joinpath(*value.split("/"))
    if is_link_or_junction(target):
        raise ValueError("dataset byPath is symlinked")
    try:
        resolved = target.resolve(strict=True)
        parent = project.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("local byPath semantic model missing") from exc
    if (is_link_or_junction(resolved) or resolved.parent != parent
            or not resolved.is_dir() or not resolved.name.endswith(".SemanticModel")):
        raise ValueError("dataset byPath escapes project or is not a semantic-model directory")
    return resolved, "byPath_source_checked"


def assess(
    project: Path, pid: int, process: Mapping[str, Any],
    preview: Mapping[str, Any], *,
    native_save_witness: Mapping[str, Any] | None = None,
    interaction_terminal: bool = False,
) -> dict[str, Any]:
    """Strict file attestation, or explicitly labeled post-interaction observation.

    The terminal observation may prove identity despite a dirty UI, but must
    NEVER report a new saved-file attestation or status=pass in that case.
    """
    evidence: dict[str, Any] = {
        "schema": SCHEMA, "desktop_pid": pid, "loaded_file_attested": False,
        "status": "blocked", "reason": "missing source/host identity",
    }

    def block(reason: str) -> dict[str, Any]:
        evidence["reason"] = reason
        return evidence

    if type(pid) is not int or pid <= 0:
        return block("invalid Desktop process ID")
    if not isinstance(process, Mapping) or not isinstance(preview, Mapping):
        return block("missing OS process or Desktop preview registry evidence")
    try:
        wrapper, report = project_artifacts(project)
    except (OSError, ValueError, TypeError) as exc:
        return block(str(exc))
    if process.get("pid") != pid or str(process.get("name", "")).lower() != "pbidesktop.exe":
        return block("Desktop PID missing or process executable mismatch")
    args = process.get("cmdline")
    if not isinstance(args, list) or any(not isinstance(a, str) for a in args):
        return block("OS Desktop command line unavailable")
    opened = [a for a in args[1:] if a.lower().endswith(".pbip")]
    if len(opened) != 1 or not _same_path(opened[0], wrapper):
        return block("launched PBIP differs from the source project or is ambiguous")
    created = process.get("create_time")
    if not isinstance(created, (int, float)) or isinstance(created, bool) or created <= 0:
        return block("OS process creation timestamp missing")
    data = preview.get("data")
    if not isinstance(data, Mapping) or data.get("state") != "ready":
        return block("Desktop Bridge is not in ready state")
    details = data.get("details")
    if not isinstance(details, Mapping) or type(details.get("hasUnsavedChanges")) is not bool:
        return block("Desktop Bridge saved-state flag missing")
    dirty = details["hasUnsavedChanges"]
    if dirty and not interaction_terminal:
        return block("Desktop currently has unsaved changes")
    reports = data.get("reports")
    if not isinstance(reports, list) or len(reports) != 1:
        return block("Desktop Bridge report registry is missing or ambiguous")
    host = reports[0]
    if not isinstance(host, Mapping) or str(host.get("hostInstanceId")) != str(pid):
        return block("Desktop Bridge host PID differs from OS PID")
    if not _same_path(host.get("folder"), report):
        return block("Desktop Bridge loaded report folder differs from source")
    # Bind the semantic *definition*, not the volatile ABF/cache generated
    # when Desktop refreshes the model. Only byPath/local models are covered.
    try:
        model, model_reference = local_semantic_model(wrapper.parent, report, wrapper)
    except (OSError, ValueError, TypeError) as exc:
        return block(str(exc))
    has_local_model = model is not None
    project_resolved = wrapper.parent.resolve(strict=True)
    source_files: list[Path] = [wrapper]
    roots = [report]
    if model is not None:
        if is_link_or_junction(model):
            return block("local semantic model is symlinked")
        roots.append(model)
    for root in roots:
        if is_link_or_junction(root) or not root.resolve(strict=True).is_relative_to(project_resolved):
            return block("PBIR or semantic source contains symlinks")
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            current_dir = Path(dirpath)
            for name in list(dirnames):
                child = current_dir / name
                if is_link_or_junction(child):
                    return block("PBIR or semantic source contains symlinks")
                if name == ".pbi":
                    dirnames.remove(name)
            for name in filenames:
                child = current_dir / name
                if is_link_or_junction(child):
                    return block("PBIR or semantic source contains symlinks")
                if model is not None and root == model and name == ".platform":
                    continue
                if not child.resolve(strict=True).is_relative_to(project_resolved):
                    return block("PBIR or semantic source resolves outside project")
                source_files.append(child)
    if not source_files:
        return block("PBIR source has no files")
    try:
        latest = max(x.stat().st_mtime for x in source_files)
    except OSError:
        return block("PBIR/model source modification times unreadable")
    if native_save_witness is not None:
        # Opt-in alternative for a *proved, exact-PID* Desktop native Save.
        # Never weaken the default pre-open source freshness gate.
        from vqs.powerbi.desktop_native_provenance import verify

        verified, reason, saved_details = verify(project, pid, created, native_save_witness)
        if not verified:
            return block("native Save witness rejected: " + reason)
        if model is None or not _same_path(saved_details.get("verified_model_path"), model):
            return block("native Save witness rejected: semantic model drifted during attestation")
        evidence.update(saved_details)
        evidence["source_provenance_method"] = "native_uia_saved_source"
        if "local_model_reference" in saved_details:
            model_reference = str(saved_details["local_model_reference"])
    elif latest > created + 1:
        return block("PBIR/model source modified after the Desktop process started")
    else:
        evidence["source_provenance_method"] = "pre_open_source_age"
    evidence.update({
        "status": "blocked" if dirty else "pass",
        "loaded_file_attested": not dirty,
        "reason": ("OS/Bridge report, PID and unchanged source identity agree, "
                   "but the interactive Desktop session is unsaved; this is "
                   "NOT a fresh saved-file attestation" if dirty else
                   "OS launch path, sole Bridge registered report, PID, saved "
                   "state and verified native UIA Save source inventory agree"
                   if native_save_witness is not None else
                   "OS launch path, sole Bridge registered report, PID, saved "
                   "state and pre-open source file age agree"),
        "source_report": str(report.resolve()), "launch_wrapper": str(wrapper.resolve()),
        "desktop_create_time": created, "latest_source_mtime": latest,
        "local_model_definition_checked": has_local_model,
        "local_model_reference": model_reference,
        "source_file_count": len(source_files),
    })
    if interaction_terminal:
        evidence["interaction_terminal_identity_checked"] = True
        evidence["interaction_terminal_unsaved"] = dirty
    return evidence


def collect(
    project: Path, pid: int, *,
    native_save_witness: Mapping[str, Any] | None = None,
    interaction_terminal: bool = False,
) -> dict[str, Any]:
    """Collect real OS + Bridge metadata, never mutate or refresh the Desktop."""
    if os.name != "nt":
        return {"schema": SCHEMA, "status": "blocked",
                "desktop_pid": pid, "loaded_file_attested": False,
                "reason": "live Desktop identity requires Windows"}
    from .os_process import windows_process

    try:
        # Built-in CIM, not psutil: core stays dependency-free and the same
        # attestation runs on clean installs and CI runners.
        process = windows_process(pid)
    except (OSError, ValueError) as exc:
        return {"schema": SCHEMA, "status": "blocked",
                "desktop_pid": pid, "loaded_file_attested": False,
                "reason": f"OS process inventory unavailable: {type(exc).__name__}"}
    # Refuse a different PBIP before contacting the Bridge at all. This
    # protects other open user instances and avoids reporting their status.
    try:
        wrapper, _ = project_artifacts(project)
    except (OSError, ValueError, TypeError) as exc:
        return {"schema": SCHEMA, "status": "blocked", "desktop_pid": pid,
                "loaded_file_attested": False, "reason": str(exc)}
    cmdline = process.get("cmdline", [])
    launched = ([x for x in cmdline[1:] if isinstance(x, str)
                 and x.lower().endswith(".pbip")]
                if isinstance(cmdline, list) else [])
    if (process["name"].lower() != "pbidesktop.exe" or len(launched) != 1
            or not _same_path(launched[0], wrapper)):
        return {"schema": SCHEMA, "status": "blocked",
                "desktop_pid": pid, "loaded_file_attested": False,
                "reason": "OS process does not own exactly the requested PBIP"}
    cli = shutil.which("powerbi-report-author")
    if cli is None:
        return {"schema": SCHEMA, "status": "blocked",
                "desktop_pid": pid, "loaded_file_attested": False,
                "reason": "pinned Microsoft report authoring CLI unavailable"}
    try:
        result = subprocess.run(
            [cli, "preview", str(wrapper), "--host", "desktop", "--status"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=40, check=False,
        )
        if result.returncode:
            raise ValueError("Desktop preview status returned nonzero")
        preview = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {"schema": SCHEMA, "status": "blocked",
                "desktop_pid": pid, "loaded_file_attested": False,
                "reason": "Desktop Bridge status unavailable or malformed"}
    return assess(project, pid, process, preview, native_save_witness=native_save_witness,
                  interaction_terminal=interaction_terminal)
