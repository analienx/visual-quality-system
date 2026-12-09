"""Open a disposable fictional PBIP copy, refresh its embedded data and Save it.

Engineering setup for native design runs on a cache-less demo copy (for
example the fictional Contoso example, whose M partitions generate their own
data). Uses the pinned Modeling MCP ``RefreshWithXMLA`` (Full) against the
opened Desktop's own model only when no import cache exists or the model is
empty, then VQS's witnessed native Save to persist the cache. Save also
rewrites report files, so the report's own bytes are restored and Desktop
reloads them. Records the settled save state. Leaves Desktop open; the
caller owns closing it. Prints a JSON summary only. Never use on customer
reports: the project must sit inside an explicit disposable root.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from vqs.capture import select_instance
from vqs.powerbi.desktop_native_save import save_and_witness
from vqs.powerbi.desktop_source import project_artifacts
from vqs.powerbi.modeling import ModelingError, ModelingScope, StdioModelingClient
from vqs.repair.runtime import LocalBridgePort, _same_path


def _wait_instance(port, report, wrapper, before, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = port.status()
        for item in payload.get("instances", []):
            if (isinstance(item, dict) and str(item.get("pid")) not in before
                    and _same_path(str(item.get("reportDir", "")), str(report))
                    and _same_path(str(item.get("currentFilePath", "")), str(wrapper))
                    and item.get("bridgeStatus") == "connected"):
                return select_instance(str(report), item["pid"], 60, status_payload=payload,
                                       owned_candidate=True)
        time.sleep(2)
    raise TimeoutError("opened demo copy never became Bridge-ready")


def _row_total(client):
    """Total rows across all model tables via one DAX query; None if unknown."""
    names = [t.get("name") for t in client._stats().get("Tables", []) if isinstance(t, dict)]
    if not names or not all(isinstance(n, str) and n for n in names):
        return None
    parts = ", ".join(f"COUNTROWS('{n.replace(chr(39), chr(39) * 2)}')" for n in names)
    payload = client._execute(f'EVALUATE ROW("n", {" + ".join(parts.split(", "))})',
                              ModelingScope(), 1)
    rows = client._rows_of(payload)
    value = next(iter(rows[0].values()), None) if rows and isinstance(rows[0], dict) else None
    return value if type(value) is int else None


def _attach(port, report, wrapper):
    """Bind an already-open copy (re-run after a partial setup)."""
    payload = port.status()
    for item in payload.get("instances", []):
        if (isinstance(item, dict) and _same_path(str(item.get("reportDir", "")), str(report))
                and _same_path(str(item.get("currentFilePath", "")), str(wrapper))):
            return select_instance(str(report), item["pid"], 60, status_payload=payload,
                                   owned_candidate=True)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="disposable PBIP project directory")
    parser.add_argument("--disposable-root", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=240)
    args = parser.parse_args(argv)
    project = args.project.resolve(strict=True)
    root = args.disposable_root.resolve(strict=True)
    if project == root or not project.is_relative_to(root):
        raise SystemExit("project must be a child of --disposable-root")
    wrapper, report = project_artifacts(project)
    summary = {"schema": "vqs.populate-demo/1", "authority": "engineering_setup_only"}
    started = time.monotonic()
    port = LocalBridgePort(timeout=args.timeout)
    instance = _attach(port, report, wrapper)
    summary["reused_open_copy"] = instance is not None
    if instance is None:
        before = {str(i.get("pid")) for i in port.status().get("instances", []) if isinstance(i, dict)}
        port.open(str(wrapper), timeout=args.timeout)
        instance = _wait_instance(port, report, wrapper, before, args.timeout)
    pid = int(instance["pid"])
    summary.update(pid=pid, open_seconds=round(time.monotonic() - started, 2),
                   desktop_version=instance.get("desktopVersion"))
    had_cache = any(project.glob("*.SemanticModel/.pbi/cache.abf"))
    client = StdioModelingClient(target_pid=pid, timeout=args.timeout)
    try:
        client.connect()
        summary["rows_before"] = _row_total(client)
        refresh = not had_cache or not summary["rows_before"]
        summary["refreshed"] = refresh
        if refresh:
            refresh_started = time.monotonic()
            try:
                client._call("model_operations", {"operation": "RefreshWithXMLA", "refreshType": "Full"})
            except ModelingError as exc:
                # An empty acknowledgement is not proof either way; rows decide.
                summary["refresh_reply"] = str(exc)[:200]
            summary["refresh_seconds"] = round(time.monotonic() - refresh_started, 2)
        summary["rows_after"] = _row_total(client)
    finally:
        client.close()
    if not summary["rows_after"]:
        summary["status"] = "blocked_not_populated"
        print(json.dumps(summary, indent=2))
        return 2
    if refresh:
        # Save persists the refreshed import cache. Desktop 2.159 Save also
        # rewrites report files (drops "$schema", upgrades visualContainer to
        # the unpublished 2.14.0 so Microsoft validation cannot run): put the
        # report's own bytes back and keep only the saved model.
        kept = _report_bytes(report, wrapper)
        receipt = save_and_witness(project, pid, disposable_root=root)
        summary["save"] = {k: receipt.get(k) for k in ("status", "unsaved_after") if k in receipt}
        summary["report_files_restored"] = _restore(report, wrapper, kept)
        if summary["report_files_restored"]:
            port.reload(pid)  # apply the restored files instead of a stale-file banner
            summary["reloaded"] = True
    settled = _settled(port, report, wrapper, args.timeout)
    if settled is not None and settled.get("hasUnsavedChanges") is not False and not summary.get("reloaded"):
        # A fresh open reports unsaved; one reload, then read the settled state.
        port.reload(pid)
        summary["reloaded"] = True
        settled = _settled(port, report, wrapper, args.timeout)
    summary["unsaved"] = settled.get("hasUnsavedChanges") if settled else None
    summary["cache_abf"] = any(project.glob("*.SemanticModel/.pbi/cache.abf"))
    # An unsaved original is fine: vqs design renders the baseline in its own window.
    ok = settled is not None and summary["cache_abf"]
    summary["status"] = "populated" if ok else "blocked_not_bound" if settled is None else "blocked_no_cache"
    print(json.dumps(summary, indent=2))
    return 0 if ok else 2


def _report_bytes(report, wrapper):
    files = [wrapper, *(p for p in report.rglob("*") if p.is_file() and ".pbi" not in p.relative_to(report).parts)]
    return {p: p.read_bytes() for p in files}


def _restore(report, wrapper, kept):
    """Rewrite changed files and drop added ones; returns the count touched."""
    current = _report_bytes(report, wrapper)
    touched = 0
    for path in current.keys() - kept.keys():
        path.unlink()
        touched += 1
    for path, data in kept.items():
        if current.get(path) != data:
            path.write_bytes(data)
            touched += 1
    return touched

def _settled(port, report, wrapper, timeout):
    """Three consecutive matching reads; Desktop finishes reloads after Bridge acks."""
    deadline = time.monotonic() + timeout
    streak, last = 0, None
    while time.monotonic() < deadline:
        time.sleep(1)
        found = _attach(port, report, wrapper)
        same = found is not None and last is not None and             found.get("hasUnsavedChanges") == last.get("hasUnsavedChanges")
        streak = streak + 1 if same else (1 if found is not None else 0)
        last = found
        if streak >= 3:
            return found
    return None

if __name__ == "__main__":
    sys.exit(main())
