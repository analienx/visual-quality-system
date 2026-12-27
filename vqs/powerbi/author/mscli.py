"""Microsoft powerbi-report-author subprocess port; structured JSON contract.

The public-preview CLI emits a JSON envelope with data.result or error. Never
infer success or warnings from substring scans over minified JSON. Every
malformed/mismatched response blocks; only candidate files are validated.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

TOOL_NAME = "powerbi-report-author"
PACKAGE_NAME = "@microsoft/powerbi-report-authoring-cli"
PROBE_ARGS = ("--version",)
PROBE_TIMEOUT = 60
RAW_TAIL_LIMIT = 8192
DIAGNOSTIC_LINE_LIMIT = 50
FULL_DIAGNOSTIC_CHAR_LIMIT = 4096
SCHEMA_UNREACHABLE = "PBIR_SCHEMA_UNREACHABLE"
# The schema host is flaky; a retry re-runs the full check, it never skips it.
SCHEMA_RETRY_DELAYS = (3, 10)
# Microsoft has one code for a theme whose schema was not checked. VQS renames the case where the download failed;
# a $schema the validator does not trust is the report's own fault and stays a warning.
THEME_UNCHECKED = "PBIR_THEME_SCHEMA_UNREACHABLE"
THEME_UNREACHABLE = "PBIR_THEME_SCHEMA_DOWNLOAD_FAILED"
THEME_NOTE = ("Note: Microsoft's theme schema could not be downloaded, so the theme was not checked against it; "
              "the other checks ran. Run again to check it")
SCHEMA_NOTE = ("Note: Microsoft has not published the file schemas for this Power BI version yet, so its validator "
               "ran all other checks and skipped that one")


def _run(argv: list[str], timeout: int) -> dict[str, Any]:
    """Return command output; Windows npm CMD shims need guarded fallback."""
    try:
        completed = subprocess.run(argv, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace",
                                   timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {"returncode": None, "stdout": "", "stderr": "", "note": "timeout"}
    except (OSError, subprocess.SubprocessError):
        try:
            command = subprocess.list2cmdline(argv)
            if re.search(r'[&|^<>%!$;\r\n]', command):
                return {"returncode": None, "stdout": "", "stderr": "",
                        "note": "launch refused: metacharacters"}
            completed = subprocess.run(
                command, capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=timeout, check=False, shell=True)
        except subprocess.TimeoutExpired:
            return {"returncode": None, "stdout": "", "stderr": "", "note": "timeout"}
        except (OSError, subprocess.SubprocessError) as exc:
            return {"returncode": None, "stdout": "", "stderr": "",
                    "note": f"launch failed: {exc}"}
    return {"returncode": completed.returncode,
            "stdout": completed.stdout or "",
            "stderr": completed.stderr or "", "note": None}


def probe(tool: str = TOOL_NAME, timeout: int = PROBE_TIMEOUT) -> dict[str, Any]:
    """Record real semantic version, not the first --help line."""
    try:
        path = shutil.which(tool)
    except Exception:  # noqa: BLE001
        path = None
    record: dict[str, Any] = {
        "tool": tool, "package": PACKAGE_NAME, "available": False,
        "path": path, "version": None,
        "probe_command": [tool, *PROBE_ARGS],
        "returncode": None, "note": None}
    if path is None:
        record["note"] = "not on PATH"
        return record
    result = _run([path, *PROBE_ARGS], timeout)
    record["returncode"] = result["returncode"]
    version = result["stdout"].strip()
    if result["returncode"] != 0 or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        record["note"] = result["note"] or "version probe failed or returned non-semver"
        return record
    record["available"] = True
    record["version"] = version
    return record


def _structured(stdout: str, returncode: int) -> dict[str, Any]:
    """Interpret documented JSON validation envelope and reconcile exit code."""
    try:
        obj = json.loads(stdout)
    except (ValueError, TypeError):
        return {"status": "error", "note": "CLI stdout is not a JSON envelope",
                "errors": [], "warnings": [], "result": None}
    if not isinstance(obj, dict):
        return {"status": "error", "note": "CLI envelope is not an object",
                "errors": [], "warnings": [], "result": None}
    if "error" in obj:
        error = obj["error"]
        return {"status": "error", "note": (
            error.get("message", "CLI error envelope")
            if isinstance(error, dict) else "malformed CLI error envelope"),
            "errors": [], "warnings": [], "result": None}
    data = obj.get("data")
    if not isinstance(data, dict):
        return {"status": "error", "note": "CLI envelope missing data object",
                "errors": [], "warnings": [], "result": None}
    result = data.get("result")
    errors_count = data.get("errorCount")
    warnings_count = data.get("warningCount")
    if (result not in {"succeeded", "succeededWithWarnings", "failed"}
            or type(errors_count) is not int or errors_count < 0
            or type(warnings_count) is not int or warnings_count < 0):
        return {"status": "error", "note": "invalid result/errorCount/warningCount",
                "errors": [], "warnings": [], "result": result}
    diagnostics = data.get("diagnostics", {})
    if not isinstance(diagnostics, dict):
        return {"status": "error", "note": "diagnostics is not an object",
                "errors": [], "warnings": [], "result": result}
    errors: list[str] = []
    warnings: list[str] = []
    full_errors: list[str] = []
    full_warnings: list[str] = []
    ids: Counter[str] = Counter()
    missing: set[str] = set()
    seen_errors = 0
    seen_warnings = 0
    for code, group in diagnostics.items():
        if not isinstance(group, dict) or group.get("severity") not in {"error", "warning"}:
            return {"status": "error", "note": "malformed diagnostics group",
                    "errors": [], "warnings": [], "result": result}
        items = group.get("items")
        if not isinstance(items, list):
            return {"status": "error", "note": "malformed diagnostics items",
                    "errors": [], "warnings": [], "result": result}
        target = errors if group["severity"] == "error" else warnings
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("message"), str):
                return {"status": "error", "note": "malformed diagnostic item",
                        "errors": [], "warnings": [], "result": result}
            name = (THEME_UNREACHABLE if code == THEME_UNCHECKED and "could not be loaded: http" in item["message"]
                    else code)
            target.append(f"{name}: {item['message']}"[:300])
            digest = hashlib.sha256(item["message"].encode("utf-8", "replace")).hexdigest()[:12]
            ids[f"{group['severity']} {name}#{digest}"] += 1
            (full_errors if group["severity"] == "error"
             else full_warnings).append(f"{name}: {item['message'][:FULL_DIAGNOSTIC_CHAR_LIMIT]}")
            if code == SCHEMA_UNREACHABLE:
                missing.update(re.findall(r'JSON Schema "([^"]{1,300})"', item["message"][:400]) or ["(unnamed)"])
            if group["severity"] == "error":
                seen_errors += 1
            else:
                seen_warnings += 1
    if (seen_errors != errors_count or seen_warnings != warnings_count
            or (result == "succeeded" and (errors_count or warnings_count))
            or (result == "succeededWithWarnings" and (not warnings_count or errors_count))
            or (result == "failed" and not errors_count)
            or ((returncode == 0) != (result != "failed"))):
        return {"status": "error", "note": "CLI result/count/exit mismatch",
                "errors": errors[:DIAGNOSTIC_LINE_LIMIT],
                "warnings": warnings[:DIAGNOSTIC_LINE_LIMIT], "result": result}
    return {"status": "invalid" if result == "failed" else "valid",
            "note": None, "errors": errors[:DIAGNOSTIC_LINE_LIMIT],
            "warnings": warnings[:DIAGNOSTIC_LINE_LIMIT], "result": result,
            "errorCount": errors_count, "warningCount": warnings_count,
            # Every problem, also those beyond the capped lists: "severity CODE#message digest" -> count.
            "problemIds": dict(ids),
            "missingSchemas": sorted(missing),
            "diagnostics_full": {"errors": full_errors[:DIAGNOSTIC_LINE_LIMIT],
                                 "warnings": full_warnings[:DIAGNOSTIC_LINE_LIMIT]}}


def _problem_ids(result: dict[str, Any]) -> Counter[str]:
    ids = result.get("problemIds")
    if isinstance(ids, dict):
        return Counter(ids)
    return Counter(f"{severity} {line}" for severity in ("error", "warning")
                   for line in result.get(f"{severity}s") or [])


def _schema_unreachable(result: dict[str, Any]) -> bool:
    return any(key.split(" ", 1)[1].startswith(SCHEMA_UNREACHABLE) for key in _problem_ids(result))


def theme_unchecked(result: dict[str, Any]) -> bool:
    return any(key.split(" ", 1)[1].startswith(THEME_UNREACHABLE) for key in _problem_ids(result))


def _outage(result: dict[str, Any]) -> bool:
    """Nothing could be fetched. Microsoft publishes the schemas of a new Power BI version late, so single ones may be
    missing for months; versionMetadata, which every report names, and pagesMetadata have long been there, so if one
    of those is missing too, it is the connection."""
    missing = result.get("missingSchemas")
    return _schema_unreachable(result) and (
        not missing or any(re.search(r"/definition/(?:version|pages)Metadata/1\.|\(unnamed\)", url) for url in missing))


def schema_gap(before: dict[str, Any], after: dict[str, Any]) -> str | None:
    """Two runs that could fetch different schemas cannot be compared."""
    if (before.get("missingSchemas") or []) != (after.get("missingSchemas") or []):
        return "Microsoft's schemas were reachable in only one of the two runs; repeat"
    return None


def not_checked(result: dict[str, Any]) -> str | None:
    """Why this result proves nothing (the validator did not run, or a schema was unreachable), else None."""
    if result.get("status") not in ("valid", "invalid"):
        return str(result.get("status")) + (f" ({result['note']})" if result.get("note") else "")
    if _outage(result):
        return "Microsoft's schemas were unreachable; repeat when online"
    return None


def introduced(before: dict[str, Any], after: dict[str, Any], *, same_folder: bool) -> list[dict[str, Any]]:
    """Problems `after` has and `before` had not, one row per code: severity, code, before, after, new.

    Messages contain file paths, so they are compared one by one only within the same folder.
    shortcut: a copy elsewhere is compared per code, so one fixed plus one new problem of the same
    code cancel out; compare paths relative to the report if a restyle ever fixes errors.
    """
    # A schema that could not be fetched is no problem of the report (see schema_gap and theme_unchecked).
    def fetch(key: str) -> bool:
        return SCHEMA_UNREACHABLE in key or THEME_UNREACHABLE in key

    before, after = ({**r, "problemIds": {k: n for k, n in _problem_ids(r).items() if not fetch(k)},
                      "warningCount": (r.get("warningCount") or 0) - sum(
                          n for k, n in _problem_ids(r).items() if fetch(k))} for r in (before, after))

    def code(key: str) -> str:
        return re.split(r"[#:]", key, maxsplit=1)[0]

    def by_code(ids: Counter[str]) -> Counter[str]:
        out: Counter[str] = Counter()
        for key, count in ids.items():
            out[code(key)] += count
        return out

    old, now = _problem_ids(before), _problem_ids(after)
    old_codes, now_codes = by_code(old), by_code(now)
    new = by_code(now - old) if same_folder else now_codes - old_codes
    rows = [{"severity": key.split(" ", 1)[0], "code": key.split(" ", 1)[1],
             "before": old_codes[key], "after": now_codes[key], "new": count} for key, count in sorted(new.items())]
    for severity in ("error", "warning"):
        total_before, total_after = (r.get(f"{severity}Count") or 0 for r in (before, after))
        if total_after > total_before and not any(r["severity"] == severity for r in rows):
            rows.append({"severity": severity, "code": "(total)", "before": total_before, "after": total_after,
                         "new": total_after - total_before})
    if after.get("status") == "invalid" != before.get("status") and not any(r["severity"] == "error" for r in rows):
        rows.append({"severity": "error", "code": "(report became invalid)", "before": 0, "after": 1, "new": 1})
    return rows


def validate(report_dir: str | Path, timeout: int = 300,
             tool: str = TOOL_NAME) -> dict[str, Any]:
    """Run validate on a candidate and keep the structured result and raw tail."""
    record: dict[str, Any] = {
        "tool": tool, "package": PACKAGE_NAME,
        "command": [tool, "validate", str(report_dir)],
        "status": "error", "returncode": None, "errors": [],
        "warnings": [], "raw_tail": "", "note": None}
    try:
        path = shutil.which(tool)
    except Exception:  # noqa: BLE001
        path = None
    if path is None:
        record.update(status="missing", note="not on PATH")
        return record
    for attempt, delay in enumerate((0, *SCHEMA_RETRY_DELAYS)):
        if delay:
            time.sleep(delay)
        result = _run([path, "validate", str(report_dir)], timeout)
        # Retry while any schema fetch failed: a real warning beside it must not hide the outage.
        if result["returncode"] is None:
            break
        answer = _structured(result["stdout"], result["returncode"])
        if not (_outage(answer) or theme_unchecked(answer)):
            break
    record["schema_retries"] = attempt
    record["returncode"] = result["returncode"]
    combined = result["stdout"] + ("\n" + result["stderr"] if result["stderr"] else "")
    record["raw_tail"] = combined[-RAW_TAIL_LIMIT:]
    if result["returncode"] is None:
        record.update(status="timeout" if result["note"] == "timeout" else "error",
                      note=result["note"])
        return record
    record.update(_structured(result["stdout"], result["returncode"]))
    return record
