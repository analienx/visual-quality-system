"""Path-free compact CLI and MCP projection of a current sealed result."""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from .agent_summary import COMPACT_BUDGET_BYTES, _answered_ids, _compact_bytes
from .repair.decisions import partition_decisions, typography_groups
from .result_store import RESULT, ReceiptError, _name, canonical, read_result
from .run_store import digest_bytes

SCHEMA = "vqs.run-summary/2"
_COLLECTIONS = ("needs_review", "decision_groups", "evidence_blockers", "changes")
_OUTCOMES = {"accepted", "accepted_with_waivers", "proposal_ready", "regressed",
             "improved_not_accepted", "no_safe_fix", "not_accepted", "failed", "blocked"}
_CONTROL = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
# These are VQS-generated semantic identifiers, not filesystem paths:
# a typography cohort (visual type/property, including VCO titles) or a
# cross-page visual pair (page slug/long ID, long ID/visual slug, or ID/ID).
# All other slashes fail closed (absolute, home-relative, traversal, files).
_SEMANTIC_REF = re.compile(
    r"(?<![\w./])(?:(?:[A-Za-z][\w-]*/(?:vco\.)?[A-Za-z][\w-]*\.(?:textSize|fontSize))"
    r"|(?:[0-9a-f]{12,40}/[A-Za-z][\w-]*)"
    r"|(?:[A-Za-z][\w-]*/[0-9a-f]{12,40})"
    r"|(?:[0-9a-f]{12,40}/[0-9a-f]{12,40}))(?![\w./])"
)
_MOVE_OPTION = re.compile(
    r"(?<![\w:])move:[A-Za-z0-9_-]+:[xy]:-?\d+(?:\.\d+)?(?![\w:])"
)
_DRIVE_PATH = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:")
_ENCODED_SEPARATOR = re.compile(r"%(?:2f|5c)", re.IGNORECASE)
_CONFUSABLE_SEPARATORS = frozenset("\u2044\u2215\u29f8")


def _hash(value: Any) -> str:
    return digest_bytes(canonical(value))


def _displayable(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    # Reject compatibility slash glyphs *before* NFKC can turn them into
    # an allowed semantic separator (e.g. FULLWIDTH SOLIDUS -> "/").
    if any(char != "/" and unicodedata.normalize("NFKC", char) == "/"
           for char in value):
        return False
    normalized = unicodedata.normalize("NFKC", value)
    if any(unicodedata.category(char) in _CONTROL for char in normalized):
        return False
    # Mask only fixed VQS semantic grammars. A filename such as
    # /var/private/plan.json or C:private.json is never an exemption.
    remaining = _MOVE_OPTION.sub("option", _SEMANTIC_REF.sub("identifier", normalized))
    return not ("\\" in remaining or "/" in remaining or _DRIVE_PATH.search(remaining)
                or _ENCODED_SEPARATOR.search(remaining)
                or any(char in _CONFUSABLE_SEPARATORS for char in remaining))


def _portable_run_id(value: object, *, max_bytes: int = 96) -> str | None:
    if not _displayable(value):
        return None
    assert isinstance(value, str)
    try:
        return _name(value) if len(value.encode("utf-8")) <= max_bytes else None
    except ValueError:
        return None


def _empty_details() -> dict:
    return {"needs_review": [], "decision_groups": [], "evidence_blockers": [],
            "changes": {"verification": "unavailable", "files": []}, "adopt": None}


def _blocked(rid: str | None, reason: str) -> dict:
    return {"schema": SCHEMA, "tool": "vqs.run", "status": "blocked", "reason_code": reason,
            "verdict": "blocked", "outcome": "blocked", "run_id": rid,
            "result_ref": None, "source_sha256": None, "model_sha256": None,
            "decision_source_sha256": None, "counts": dict.fromkeys(_COLLECTIONS, 0),
            "digests": dict.fromkeys(_COLLECTIONS, _hash([])), **_empty_details()}


def _options(record: dict) -> list[dict]:
    return [{key: option[key] for key in ("id", "label", "effect")}
            for option in record["options"]]


def _display_values(rows: list[dict]):
    for row in rows:
        for key, value in row.items():
            if key == "options":
                yield from _display_values(value)
            elif key == "members":
                yield from value
            else:
                yield value


def _adoption(payload: dict, questions: list[dict], blockers: list[dict], triage: dict) -> dict | None:
    envelope = payload["envelope"]
    summary = envelope["summary"]
    identities = payload["identities"]
    if (envelope["scope"] != "static" or envelope["verdict"] != "pass"
            or summary.get("acceptance") is not True or questions or blockers
            or triage.get("deferred_ids") or payload["changes"]["verification"] != "verified"
            or identities["run_start"]["status"] != "verified"
            or identities["candidate"]["status"] != "verified"):
        return None
    repair = next((run for run in payload["child_runs"]
                   if run["stage"] == "repair" and run["status"] == "completed"), None)
    # The coordinator appends "-repair" to the <=96-byte parent ID. Its
    # legitimate child can therefore exceed the parent's compact limit.
    if repair and (rid := _portable_run_id(repair["run_id"], max_bytes=96 + len("-repair"))):
        return {"tool": "vqs_promote", "run_id": rid, "scope": "static",
                "owner_approval_required": True}
    return None


_SKIP_SEGMENTS = {"visual", "properties", "expr", "Literal", "Value", "solid", "color", "0"}


def _shown(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    text = text if len(text) <= 60 else text[:57] + "..."
    return text if _displayable(text) else "(not shown)"


def _edits(item: dict) -> list[dict]:
    """Readable page/visual/property rows; the path itself never leaves the receipt."""
    parts = str(item.get("path") or "").split("/")
    page = parts[2] if len(parts) > 2 and parts[:2] == ["definition", "pages"] else None
    visual = parts[4] if len(parts) > 4 and parts[3] == "visuals" else None
    rows = []
    for change in item["json_changes"]:
        segments = [s for s in change["pointer"].split("/")[1:] if s not in _SKIP_SEGMENTS]
        prop = ".".join(segments) or "(document)"
        before, after = change["before"], change["after"]
        rows.append({"page": page if page and _displayable(page) else None,
                     "visual": visual if visual and _displayable(visual) else None,
                     "property": prop if _displayable(prop) else "(not shown)",
                     "from": _shown(before["value"]) if before["present"] else "(absent)",
                     "to": _shown(after["value"]) if after["present"] else "(removed)"})
    return rows


def _project(payload: dict, reference: dict) -> dict:
    envelope = payload["envelope"]
    summary = envelope["summary"]
    triage = summary.get("repair_triage", {})
    questions, blockers = partition_decisions(triage.get("decisions", []), triage.get("evidence_blockers"))
    decision_log = summary.get("owner_decisions") or {}
    answered = _answered_ids({"owner_decisions": decision_log.get("answered", [])})
    questions = [question for question in questions if question["decision_id"] not in answered]
    needs_review = [{key: item[key] for key in ("decision_id", "check", "question")}
                    | {"options": _options(item)} for item in questions]
    groups = [{key: item[key] for key in ("decision_id", "label", "members")}
              | {"options": _options(item)} for item in typography_groups(questions)]
    evidence = sorted(({"check": item["check"], "blocker_id": _hash(item), "classification": "unsupported"}
                       for item in blockers), key=lambda item: item["blocker_id"])
    verification = payload["changes"]["verification"]
    files = [{key: item[key] for key in ("kind", "before_sha256", "after_sha256")}
             | {"change_id": _hash(item), "json_change_count": len(item["json_changes"])}
             for item in payload["changes"]["files"]] if verification == "verified" else []
    verdict, outcome = envelope["verdict"], envelope["outcome"]
    source = payload["identities"]["run_start"]
    source_sha256, model_sha256 = ((source["source_sha256"], source["model_sha256"])
                                  if source["status"] == "verified" else (None, None))
    decision_source = triage.get("decision_source_sha256")
    # A sealed blocked run may have a source digest in its decision triage
    # even when run_start was blocked (e.g. no runtime model). Do not treat
    # an unverified run-start identity as an attested digest to compare.
    if outcome not in _OUTCOMES or (source["status"] == "verified"
                                  and decision_source is not None
                                  and decision_source != source_sha256):
        raise ValueError("unsupported result projection shape")
    edits = ([row for item in payload["changes"]["files"] for row in _edits(item)]
             if verification == "verified" else [])
    collections = dict(zip(_COLLECTIONS, (needs_review, groups, evidence, files), strict=True))
    result = {"schema": SCHEMA, "tool": "vqs.run", "status": "verified", "reason_code": None,
              "verdict": verdict, "outcome": outcome, "run_id": reference["run_id"], "result_ref": reference,
              "source_sha256": source_sha256, "model_sha256": model_sha256,
              "decision_source_sha256": decision_source, "needs_review": needs_review,
              "decision_groups": groups, "evidence_blockers": evidence,
              "changes": {"verification": verification, "files": files,
                          **({"edits": edits, "edits_omitted": 0} if edits else {})},
              "counts": {name: len(rows) for name, rows in collections.items()},
              "digests": {name: _hash(rows) for name, rows in collections.items()},
              "adopt": _adoption(payload, questions, blockers, triage)}
    consistency = summary.get("consistency_after")
    if isinstance(consistency, dict):
        result["consistency"] = {key: consistency.get(key) for key in ("subject", "status", "review", "advisory")}
    if not all(_displayable(value) for value in _display_values(needs_review + groups + evidence)):
        status, reason = "private_details_required", "unsafe_display_fields"
    else:
        # Edit rows are a readable convenience: trim them to fit, never overflow a verified run.
        while edits and _compact_bytes(result) > COMPACT_BUDGET_BYTES:
            edits.pop()
            result["changes"]["edits_omitted"] += 1
        if _compact_bytes(result) > COMPACT_BUDGET_BYTES:
            # Also a convenience: vqs_xray gives the same count; never block a verified run for it.
            result.pop("consistency", None)
        if _compact_bytes(result) <= COMPACT_BUDGET_BYTES:
            return result
        status, reason = "compact_overflow", "response_over_budget"
    return {**result, **_empty_details(), "status": status, "reason_code": reason,
            "verdict": "blocked", "outcome": "blocked"}


def summarize_verified(envelope: dict, run_root: str | Path) -> dict:
    """Verify a result from the caller's private store before emitting evidence."""
    rid = _portable_run_id(envelope.get("run_id"))
    ref = envelope.get("result_ref")
    if ref is None:
        # Invalid config/source arguments can block before a run directory
        # exists. That is a preflight refusal, not a missing sealed receipt.
        preflight = (envelope.get("tool") == "vqs.run"
                     and envelope.get("verdict") == "blocked"
                     and not envelope.get("run_dir")
                     and not envelope.get("stages"))
        return _blocked(rid, "preflight_blocked" if preflight else "receipt_missing")
    if rid is None:
        return _blocked(None, "unsupported_result_shape")
    try:
        payload = read_result(Path(run_root) / rid, current=True)
        expected = {"schema": RESULT, "run_id": rid, "path": "result.json", "sha256": _hash(payload)}
        if ref != expected:
            return _blocked(rid, "receipt_unverifiable")
    except (ReceiptError, OSError, TypeError, ValueError):
        return _blocked(rid, "receipt_unverifiable")
    try:
        return _project(payload, expected)
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError, RecursionError):
        return _blocked(rid, "unsupported_result_shape")
