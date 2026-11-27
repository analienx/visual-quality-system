"""Private coordinator result receipts. Manifest publication is the commit point."""
from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import re
import stat
import tempfile
from pathlib import Path, PureWindowsPath
from typing import Any

from .run_store import _validate_name, digest_bytes, verify_seal

MANIFEST = "vqs.run-manifest/2"
RESULT = "vqs.run-result/1"
PIPELINE = "vqs.run/1"
JSON_LIMIT = 32 * 1024 * 1024
LOG_LIMIT = 2 * JSON_LIMIT
DIFF_FILE_LIMIT = JSON_LIMIT
DIFF_TOTAL_LIMIT = 2 * DIFF_FILE_LIMIT
DIFF_ENTRY_LIMIT = 32_768
DIFF_PATH_LIMIT = 4_096
TERMINAL = {"completed": "pass", "failed": "fail", "blocked": "blocked"}
CHILDREN = {"review": "vqs.check/1", "remeasure": "vqs.check/1",
            "repair": "vqs.repair/1", "verify": "vqs.verify-runtime/1"}
INPUT_DIGESTS = {"config_sha256", "effective_policy_sha256", "facts_sha256",
                 "plan_sha256", "decisions_sha256"}
SUBJECT = {"source_sha256", "model_sha256", "status"}
TREES = {"original_tree_sha256", "candidate_tree_sha256"}
CHILD_BINDINGS = (SUBJECT - {"status"}) | TREES
PATHS = {"report_dir", "model_dir", "candidate_root", "plan_path"}
PARAM_DIGESTS = INPUT_DIGESTS | {"source_sha256", "model_sha256", "authoring_attestation_sha256"}
PARAMS = PATHS | PARAM_DIGESTS | {"mode", "scope", "authoring_backend", "fixer_id"}
HEADER = {"schema", "pipeline", "run_id", "status", "resumed_from", "params"}
MANIFEST_KEYS = HEADER | {"sealed", "event_count", "events_sha256", "artifacts",
                          "bindings", "sealed_sha256"}
FILES = {"result": "result.json", "stages": "stages.json"}
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_JSON_TYPES = {".json", ".pbir", ".pbip"}
_OPAQUE_TYPES = {".tmdl", ".png", ".jpg", ".jpeg", ".webp"}


class ReceiptError(ValueError):
    """Evidence is absent, ambiguous, inconsistent, or unreadable."""


def _require(condition: Any, message: str) -> None:
    if not condition:
        raise ReceiptError(message)


def _keys(value: Any, keys: set[str]) -> bool:
    return isinstance(value, dict) and value.keys() == keys


def _digest(value: Any, *, optional: bool = False) -> bool:
    return (optional and value is None) or (isinstance(value, str) and bool(_DIGEST.fullmatch(value)))


def _name(value: Any) -> str:
    name = _validate_name(value, "run ID")
    _require(not name.endswith((".", " ")) and not any(ord(ch) < 32 for ch in name)
             and all(ch not in '<>"|?*' for ch in name)
             and not PureWindowsPath(name).is_reserved(), "run ID is not a portable path segment")
    return name


def _bounds(value: Any, level: int = 1) -> None:
    _require(level <= 64, "JSON nesting limit exceeded")
    if isinstance(value, dict):
        for item in value.values():
            _bounds(item, level + 1)
    elif isinstance(value, list):
        for item in value:
            _bounds(item, level + 1)
    elif isinstance(value, float):
        _require(math.isfinite(value), "non-finite JSON number")


def canonical(value: Any) -> bytes:
    _bounds(value)
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False) + "\n").encode("utf-8")
    _require(len(raw) <= JSON_LIMIT, "JSON size limit exceeded")
    return raw


def _pairs(items: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in items:
        _require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def _constant(_: str) -> Any:
    raise ReceiptError("non-finite JSON number")


def _decode(raw: bytes, *, require_canonical: bool = False, pbir: bool = False) -> Any:
    if not pbir:
        _require(len(raw) <= JSON_LIMIT, "JSON size limit exceeded")
    try:
        value = json.loads(raw.decode("utf-8-sig" if pbir else "utf-8"),
                           object_pairs_hook=_pairs, parse_constant=_constant)
        _bounds(value)
        if require_canonical:
            _require(canonical(value) == raw, "receipt JSON is not canonical")
        return value
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ReceiptError(f"unreadable receipt JSON: {exc}") from exc


def _physical(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    right_kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    _require(right_kind and not reparse and (directory or info.st_nlink == 1),
             "receipt path is not a physical, unshared file or directory")
    return info


def _bytes(path: Path, limit: int = JSON_LIMIT) -> bytes:
    seen = _physical(path)
    _require(seen.st_size <= limit, "receipt file size limit exceeded")
    with path.open("rb") as stream:
        _require(os.path.samestat(seen, os.fstat(stream.fileno())), "receipt path changed")
        raw = stream.read(seen.st_size + 1)
    _require(len(raw) == seen.st_size, "receipt file size changed during read")
    return raw


def _params(params: Any) -> None:
    _require(_keys(params, PARAMS), "invalid run parameters")
    _require(params["mode"] in ("review", "propose", "repair")
             and params["scope"] in ("static", "desktop", "release"),
             "invalid run mode or scope")
    for key in ("fixer_id", "authoring_backend"):
        _require(isinstance(params[key], str) and params[key], f"invalid {key}")
    for key in PATHS:
        value = params[key]
        _require(value is None or isinstance(value, str) and value and "\x00" not in value,
                 f"invalid {key}")
    for key in PARAM_DIGESTS:
        _require(_digest(params[key], optional=key not in {"config_sha256", "effective_policy_sha256"}),
                 f"invalid {key}")
    _require(params["report_dir"] is not None or params["facts_sha256"] is not None,
             "run has no input")


def _header(doc: dict, run_dir: Path) -> None:
    _require(doc["schema"] == MANIFEST and doc["pipeline"] == PIPELINE,
             "unsupported coordinator manifest version")
    _require(_name(doc["run_id"]) == run_dir.name, "manifest run ID differs")
    if doc["resumed_from"] is not None:
        _require(_name(doc["resumed_from"]) != doc["run_id"], "run cannot resume itself")
    _params(doc["params"])


def read_open_manifest(run_dir: Path) -> dict:
    """Read opening parameters only. Never confers stage or result authority."""
    _physical(run_dir, directory=True)
    doc = _decode(_bytes(run_dir / "manifest.json"))
    _require(_keys(doc, HEADER) and doc["status"] == "active", "invalid opening manifest")
    _header(doc, run_dir)
    return doc


def measure_subject(report: str | None, model: str | None, scope: str) -> dict:
    """Re-read source/model identities using the engine's source universe."""
    from .pbir import _resolve_model_dir, resolved_model_digest, source_inventory
    from .pipeline import _model_digest

    if report is None:
        return {"source_sha256": None, "model_sha256": None, "status": "inapplicable"}
    try:
        _physical(Path(report), directory=True)
        linked, rule, _ = resolved_model_digest(report)
        observed_model = linked
        correct_model_path = True
        if model is not None:
            path = Path(model)
            definition = path / "definition"
            path = definition if definition.is_dir() and linked is not None else path
            _physical(path, directory=True)
            observed_model = _model_digest(str(path))
            if linked is not None:
                resolved, _, _ = _resolve_model_dir(Path(report))
                correct_model_path = resolved is not None and os.path.samefile(path, resolved)
        inventory = source_inventory(Path(report))
        valid = (rule in (None, "model_reference_absent")
                 and bool(inventory["report_files"])
                 and all(issue["rule"] == "model_reference_absent" for issue in inventory["issues"])
                 and correct_model_path
                 and (model is None or observed_model is not None)
                 and (linked is None or linked == observed_model)
                 and (observed_model is not None or scope == "static"))
        return {"source_sha256": inventory["digest"], "model_sha256": observed_model,
                "status": "verified" if valid else "blocked"}
    except (OSError, ValueError, RuntimeError):
        return {"source_sha256": None, "model_sha256": None, "status": "blocked"}


def _json_side(value: Any, absent: Any) -> dict:
    return {"present": False} if value is absent else {"present": True, "value": value}


def _inventory(root: Path, entry_budget: int, byte_budget: int) -> tuple[dict[str, Path], int, int]:
    _physical(root, directory=True)
    files: dict[str, Path] = {}
    seen: set[str] = set()
    stack = [root]
    while stack:
        with os.scandir(stack.pop()) as entries:
            for entry in entries:
                entry_budget -= 1
                _require(entry_budget >= 0, "candidate diff entry limit exceeded")
                path = Path(entry.path)
                rel = path.relative_to(root).as_posix()
                path_bytes = len(rel.encode("utf-8"))
                _require(path_bytes <= DIFF_PATH_LIMIT, "candidate diff path size limit exceeded")
                byte_budget -= path_bytes + 2
                _require(byte_budget >= 0, "candidate diff input size limit exceeded")
                folded = rel.casefold()
                _require(folded not in seen, "case-colliding report paths")
                seen.add(folded)
                if entry.is_dir(follow_symlinks=False):
                    _physical(path, directory=True)
                    stack.append(path)
                else:
                    _physical(path)
                    files[rel] = path
    return files, entry_budget, byte_budget


def _pointer(path: tuple) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in path)


def _observe_diff(original: Path, candidate: Path) -> tuple[list[dict], str, str]:
    from .repair.regress import _MISSING, _diff_paths, _node_at

    before, entries, remaining = _inventory(original, DIFF_ENTRY_LIMIT, DIFF_TOTAL_LIMIT)
    after, _, remaining = _inventory(candidate, entries, remaining)
    trees = [hashlib.sha256(), hashlib.sha256()]
    files = []
    for rel in sorted(before.keys() | after.keys()):
        contents = []
        for tree, paths in zip(trees, (before, after), strict=True):
            path = paths.get(rel)
            raw = None
            if path is not None:
                raw = _bytes(path, limit=min(DIFF_FILE_LIMIT, remaining))
                remaining -= len(raw)
                for part in (rel.encode("utf-8"), b"\0", raw, b"\0"):
                    tree.update(part)
            contents.append(raw)
        prev, new = contents
        if prev == new:
            continue
        changes = []
        suffix = Path(rel).suffix.lower()
        if suffix in _JSON_TYPES:
            a = _MISSING if prev is None else _decode(prev, pbir=True)
            b = _MISSING if new is None else _decode(new, pbir=True)
            for path in sorted(_diff_paths(a, b), key=_pointer):
                changes.append({"pointer": _pointer(path),
                                "before": _json_side(_node_at(a, list(path)), _MISSING),
                                "after": _json_side(_node_at(b, list(path)), _MISSING)})
        else:
            _require(suffix in _OPAQUE_TYPES, "changed file type lacks a receipt contract")
        files.append({"path": rel, "kind": "add" if prev is None else "delete" if new is None else "modify",
                      "before_sha256": None if prev is None else digest_bytes(prev),
                      "after_sha256": None if new is None else digest_bytes(new),
                      "json_changes": changes})
    return files, trees[0].hexdigest(), trees[1].hexdigest()


def _same_file(path: Any, expected: Path) -> bool:
    return isinstance(path, str) and os.path.samefile(path, expected)


def _subject_path(path: Any, expected: Any, current: bool) -> bool:
    if not isinstance(path, str) or not isinstance(expected, str):
        return False
    if current:
        return _same_file(path, Path(expected))
    return os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(expected))


def _child(run_root: Path, stage: dict, identities: dict, params: dict,
           candidate_path: str | None, *, current: bool) -> dict:
    name = stage["stage"]
    rid = _name(stage.get("run_id"))
    path = run_root / rid
    _physical(path, directory=True)
    _require(_same_file(stage.get("run_dir"), path), "child path differs from run root and ID")
    raw = _bytes(path / "manifest.json")
    manifest = _decode(raw)
    _require(isinstance(manifest, dict) and manifest.get("status") in tuple(TERMINAL)
             and manifest.get("run_id") == rid
             and manifest.get("pipeline") == CHILDREN[name], "wrong child manifest identity")
    _require(not verify_seal(path) and raw == _bytes(path / "manifest.json"),
             "child manifest or artifacts do not verify")
    artifacts = manifest.get("artifacts")
    _require(isinstance(artifacts, dict), "child has no sealed artifacts")
    subject = identities["candidate"] if name == "remeasure" else identities["run_start"]
    binding = {key: subject.get(key) for key in CHILD_BINDINGS}
    if name in ("review", "remeasure"):
        _require(all(key in artifacts and artifacts[key] == binding[key]
                     for key in ("source_sha256", "model_sha256")), "wrong child source or model")
        check_bindings = manifest.get("bindings")
        _require(isinstance(check_bindings, dict) and all(
            check_bindings.get(key) == params[key]
            for key in ("config_sha256", "effective_policy_sha256")), "wrong child policy or config")
        evidence = stage.get("evidence")
        expected = evidence.get("verdict", stage["status"]) if isinstance(evidence, dict) else stage["status"]
        _require(TERMINAL[manifest["status"]] == expected, "child verdict differs from review stage")
    else:
        tree = identities["candidate"]
        binding.update({key: tree[key] for key in TREES})
        _require(all(_digest(binding[key]) for key in TREES), "child lacks a verified candidate tree")
        _require(TERMINAL[manifest["status"]] == stage["status"], "child verdict differs from stage")
        if name == "repair":
            repair = manifest.get("repair")
            _require(isinstance(repair, dict)
                     and _subject_path(repair.get("original"), params["report_dir"], current)
                     and _subject_path(repair.get("candidate"), candidate_path, current),
                     "repair paths differ from parent identities")
            pins = {"original_source_sha256": binding["source_sha256"],
                    "original_model_sha256": binding["model_sha256"],
                    "before": binding["original_tree_sha256"],
                    "after": binding["candidate_tree_sha256"]}
            _require(all(key in artifacts and artifacts[key] == pin for key, pin in pins.items()),
                     "wrong child repair source, model or tree")
        else:
            # Coordinator runtime checks currently do not produce a sealed
            # runtime child; if a producer does, it must carry these pins.
            _require(all(key in artifacts and artifacts[key] == pin for key, pin in binding.items()),
                     "runtime child lacks exact source, model and tree bindings")
    return {"stage": name, "run_id": rid, "pipeline": manifest["pipeline"],
            "status": manifest["status"], "manifest_sha256": digest_bytes(raw), "bindings": binding}


def _children(run_dir: Path, stages: list[dict], identities: dict, params: dict,
              candidate: str | None, *, current: bool) -> list[dict]:
    rows = []
    seen = set()
    for stage in stages:
        if stage["stage"] not in CHILDREN:
            continue
        if stage["stage"] == "verify" and stage.get("run_id") is None:
            continue  # in-process confinement verification is not a sealed child
        if stage.get("run_id") is None and stage.get("run_dir") is None:
            _require(stage["status"] in ("blocked", "fail", "not_run"),
                     "passed stage has no sealed child")
            continue
        child = _child(run_dir.parent, stage, identities, params, candidate, current=current)
        _require(child["run_id"] not in seen, "duplicate child run")
        seen.add(child["run_id"])
        rows.append(child)
    return sorted(rows, key=lambda row: (row["stage"], row["run_id"]))


def _repair_evidence(run_dir: Path, child: dict, plan: dict, candidate: dict) -> list[dict]:
    from .pipeline import _canonical_sha256

    child_dir = run_dir.parent / child["run_id"]
    raw = _bytes(child_dir / "manifest.json")
    _require(digest_bytes(raw) == child["manifest_sha256"], "repair child changed")
    manifest = _decode(raw)
    entry = manifest["artifacts"].get("edits")
    _require(isinstance(entry, dict) and entry.get("path") == "repairs.json"
             and _digest(entry.get("sha256"))
             and manifest["artifacts"].get("plan_sha256") == _canonical_sha256(plan),
             "repair evidence does not bind the declared plan")
    raw_edits = _bytes(child_dir / "repairs.json")
    _require(digest_bytes(raw_edits) == entry["sha256"], "repair edits changed")
    edits = _decode(raw_edits)
    _require(isinstance(edits, dict) and isinstance(edits.get("edits"), list)
             and edits.get("source_sha256") == candidate["source_sha256"]
             and edits.get("before") == candidate["original_tree_sha256"]
             and edits.get("after") == candidate["candidate_tree_sha256"],
             "repair edits do not bind candidate source and trees")
    model = edits.get("model")
    _require(isinstance(model, dict) and model.get("kind") in ("absent", "byPath")
             and model.get("digest") == candidate["model_sha256"],
             "repair evidence does not bind candidate model")
    return edits["edits"]


def _plan_digest(plan: Any) -> str | None:
    _require(plan is None or isinstance(plan, dict), "invalid declared plan")
    return None if plan is None else digest_bytes(canonical(plan))


def prepare(run_dir: Path, stages: list[dict], *, candidate: str | None, plan: dict | None,
            verified: bool, start: dict) -> tuple[dict, list[str]]:
    """Observe the result inputs and return blockers before terminal publication."""
    from .repair.regress import verify_candidate

    params = read_open_manifest(run_dir)["params"]
    end = measure_subject(params["report_dir"], params["model_dir"], params["scope"])
    cand = measure_subject(candidate, None, params["scope"])
    problems: list[str] = []
    if end != start or end["status"] == "blocked":
        problems.append("source or model identity changed or could not be measured")
    cand.update(dict.fromkeys(TREES))
    changes = {"declared_plan_sha256": _plan_digest(plan), "verification": "not_run",
               "files": [], "problems": []}
    if candidate is not None:
        _require(params["report_dir"] is not None and isinstance(plan, dict),
                 "candidate lacks original or declared plan")
        try:
            files, before, after = _observe_diff(Path(params["report_dir"]), Path(candidate))
        except (OSError, ReceiptError) as exc:
            raise ReceiptError(f"candidate changes could not be observed: {exc}") from exc
        cand.update(original_tree_sha256=before, candidate_tree_sha256=after)
        changes["files"] = files
        if cand["status"] != "verified" or not verified:
            problems.append("candidate identity or confinement was not verified")
    identities = {key: params[key] for key in INPUT_DIGESTS}
    identities.update(run_start=start, run_end=end, candidate=cand)
    children = _children(run_dir, stages, identities, params, candidate, current=True)
    if candidate is not None:
        repair = next((child for child in children if child["stage"] == "repair"), None)
        _require(repair is not None, "candidate has no sealed repair child")
        edits = _repair_evidence(run_dir, repair, plan, cand)
        compared = verify_candidate(params["report_dir"], candidate, edits)
        changes["problems"] = compared.get("problems", [])
        if compared["verdict"] != "pass":
            problems.append("observed candidate changes exceed declared edits")
        changes["verification"] = "blocked" if problems else "verified"
    return {"identities": identities, "changes": changes, "child_runs": children}, problems


def _subject(row: Any, *, candidate: bool = False) -> None:
    _require(_keys(row, SUBJECT | (TREES if candidate else set()))
             and row["status"] in ("verified", "inapplicable", "blocked"),
             "invalid recorded subject shape")
    for key in row.keys() - {"status"}:
        _require(_digest(row[key], optional=True), "invalid subject digest")
    if row["status"] == "inapplicable":
        _require(all(row[key] is None for key in row.keys() - {"status"}),
                 "inapplicable subject contains digests")
    if row["status"] == "verified":
        _require(_digest(row["source_sha256"]), "verified subject has no source digest")
        if candidate:
            _require(all(_digest(row[key]) for key in TREES), "verified candidate has no tree digest")


def _changes(changes: Any, plan: Any) -> None:
    _require(_keys(changes, {"declared_plan_sha256", "verification", "files", "problems"})
             and changes["declared_plan_sha256"] == _plan_digest(plan)
             and changes["verification"] in ("verified", "not_run", "blocked")
             and isinstance(changes["files"], list) and isinstance(changes["problems"], list),
             "invalid declared or observed changes")
    seen = set()
    previous = ""
    for row in changes["files"]:
        _require(_keys(row, {"path", "kind", "before_sha256", "after_sha256", "json_changes"})
                 and row["kind"] in ("add", "delete", "modify")
                 and isinstance(row["json_changes"], list), "invalid file change")
        path = row["path"]
        _require(isinstance(path, str) and path > previous and path.casefold() not in seen,
                 "duplicate or unordered file changes")
        for part in path.split("/"):
            _name(part)
        _require((row["before_sha256"] is None if row["kind"] == "add"
                  else _digest(row["before_sha256"]))
                 and (row["after_sha256"] is None if row["kind"] == "delete"
                      else _digest(row["after_sha256"]))
                 and row["before_sha256"] != row["after_sha256"], "wrong file change digests")
        suffix = Path(path).suffix.lower()
        _require(suffix in _JSON_TYPES or suffix in _OPAQUE_TYPES and not row["json_changes"],
                 "unsupported observed file type")
        previous_pointer = None
        for change in row["json_changes"]:
            _require(_keys(change, {"pointer", "before", "after"})
                     and isinstance(change["pointer"], str)
                     and (not change["pointer"] or change["pointer"].startswith("/"))
                     and re.search(r"~(?![01])", change["pointer"]) is None
                     and (previous_pointer is None or change["pointer"] > previous_pointer),
                     "invalid or unordered JSON Pointer")
            for side in (change["before"], change["after"]):
                _require(isinstance(side, dict) and type(side.get("present")) is bool
                         and _keys(side, {"present", "value"} if side["present"] else {"present"}),
                         "invalid observed JSON value")
            _require(canonical(change["before"]) != canonical(change["after"]),
                     "observed JSON change is identical")
            previous_pointer = change["pointer"]
        previous = path
        seen.add(path.casefold())


def _validate_payload(run_dir: Path, manifest: dict, payload: Any, stages: Any, *, current: bool) -> None:
    from .coordinator import STAGE_ORDER

    _require(_keys(payload, {"schema", "envelope", "identities", "changes", "child_runs"})
             and payload["schema"] == RESULT, "invalid result shape or version")
    envelope = payload["envelope"]
    required = {"schema_version", "tool", "run_id", "run_dir", "scope", "verdict", "coverage",
                "findings", "evidence", "blocked_reasons", "next_actions", "provenance",
                "stages", "summary", "plan", "review_verdict", "quality_after", "outcome"}
    params = manifest["params"]
    _require(_keys(envelope, required) and envelope["schema_version"] == "vqs.tool/1"
             and envelope["tool"] == "vqs.run" and envelope["run_id"] == manifest["run_id"]
             and _same_file(envelope["run_dir"], run_dir) and envelope["scope"] == params["scope"]
             and envelope["verdict"] == TERMINAL[manifest["status"]], "wrong result envelope identity")
    for key in ("coverage", "provenance", "summary"):
        _require(isinstance(envelope[key], dict), f"invalid envelope {key}")
    for key in ("findings", "evidence", "blocked_reasons", "next_actions"):
        _require(isinstance(envelope[key], list), f"invalid envelope {key}")
    _require(all(isinstance(entry, dict) for key in ("findings", "evidence") for entry in envelope[key])
             and all(isinstance(entry, str) for key in ("blocked_reasons", "next_actions")
                     for entry in envelope[key]), "invalid result envelope collection")
    _require(isinstance(stages, list) and stages and canonical(stages) == canonical(envelope["stages"]),
             "result stages do not match sealed ledger")
    names = []
    for row in stages:
        _require(isinstance(row, dict) and row.get("stage") in STAGE_ORDER
                 and row.keys() <= {"stage", "status", "reason", "run_id", "run_dir", "evidence"}
                 and row.get("status") in ("pass", "fail", "blocked", "not_run"),
                 "malformed result stage")
        for key in ("reason", "run_dir"):
            if key in row:
                _require(isinstance(row[key], str) and row[key], f"malformed stage {key}")
        if "run_id" in row:
            _name(row["run_id"])
        names.append(row["stage"])
    _require(names == sorted(set(names), key=STAGE_ORDER.index) and names[-1] == "summary"
             and stages[-1]["status"] == envelope["verdict"], "summary or stage list is inconsistent")
    identities = payload["identities"]
    _require(_keys(identities, INPUT_DIGESTS | {"run_start", "run_end", "candidate"})
             and all(identities[key] == params[key] for key in INPUT_DIGESTS),
             "result input digests differ from manifest")
    for key in ("run_start", "run_end", "candidate"):
        _subject(identities[key], candidate=(key == "candidate"))
    _require(all(identities["run_start"][key] == params[key]
                 for key in ("source_sha256", "model_sha256")), "wrong run-start subject digest")
    if params["report_dir"] is None:
        _require(identities["run_start"]["status"] == identities["run_end"]["status"] == "inapplicable",
                 "facts-only result claims a report identity")
    if envelope["verdict"] != "blocked":
        _require(identities["run_start"] == identities["run_end"]
                 and identities["run_start"]["status"] == (
                     "verified" if params["report_dir"] is not None else "inapplicable")
                 and (params["plan_path"] is None or _digest(params["plan_sha256"])),
                 "required input changed or is unproven")
    _changes(payload["changes"], envelope["plan"])
    candidate = envelope["summary"].get("candidate")
    if candidate is not None and params["candidate_root"] is not None:
        _require(_subject_path(candidate, params["candidate_root"], current),
                 "candidate differs from bound candidate input")
    candidate_status = identities["candidate"]["status"]
    _require((candidate is None and candidate_status == "inapplicable"
              and payload["changes"]["verification"] == "not_run" and not payload["changes"]["files"])
             or (isinstance(candidate, str) and candidate_status != "inapplicable"
                 and payload["changes"]["verification"] in ("verified", "blocked")),
             "result candidate and change evidence disagree")
    _require(payload["changes"]["verification"] != "blocked" or envelope["verdict"] == "blocked",
             "blocked changes were promoted to a successful result")
    children = _children(run_dir, stages, identities, params, candidate, current=current)
    _require(canonical(children) == canonical(payload["child_runs"]),
             "result child bindings or manifest digest changed")
    if candidate is not None:
        repair = next((child for child in children if child["stage"] == "repair"), None)
        _require(repair is not None and isinstance(envelope["plan"], dict),
                 "candidate has no declared plan or sealed repair child")
        _repair_evidence(run_dir, repair, envelope["plan"], identities["candidate"])


def _terminal(manifest: dict, payload: dict) -> dict:
    artifacts = manifest["artifacts"]
    return {"kind": manifest["status"], "verdict": payload["envelope"]["verdict"],
            "result_sha256": artifacts["result"]["sha256"],
            "stages_sha256": artifacts["stages"]["sha256"],
            "child_runs_sha256": manifest["bindings"]["child_runs_sha256"]}


def _log(run_dir: Path) -> tuple[bytes, list[dict]]:
    raw = _bytes(run_dir / "events.jsonl", LOG_LIMIT)
    _require(raw.endswith(b"\n"), "missing event-log newline")
    events = [_decode(line + b"\n", require_canonical=True) for line in raw[:-1].split(b"\n")]
    _require(all(isinstance(event, dict) for event in events), "event must be an object")
    return raw, events


def _verify_log(run_dir: Path, manifest: dict, payload: dict, stages: list) -> tuple[bytes, int]:
    raw, events = _log(run_dir)
    params = manifest["params"]
    parts = [{"kind": "started", "mode": params["mode"], "scope": params["scope"]},
             *[{"kind": "stage", **row} for row in stages], _terminal(manifest, payload)]
    _require(len(parts) == len(events)
             and all(canonical(expected) == canonical(actual)
                     for expected, actual in zip(parts, events, strict=True)),
             "event log does not match the ordered ledger and result")
    return raw, len(events)


def _current(params: dict, payload: dict) -> None:
    identities = payload["identities"]
    original = params["report_dir"]
    candidate = payload["envelope"]["summary"].get("candidate")
    current = measure_subject(original, params["model_dir"], params["scope"])
    _require(current == identities["run_end"], "current source or model differs from result")
    if params["plan_path"] is not None:
        raw_plan = _bytes(Path(params["plan_path"]))
        _require(digest_bytes(raw_plan) == params["plan_sha256"], "current input plan differs from result")
    if candidate is not None:
        files, before, after = _observe_diff(Path(original), Path(candidate))
        candidate_subject = measure_subject(candidate, None, params["scope"])
        candidate_subject.update(original_tree_sha256=before, candidate_tree_sha256=after)
        _require(candidate_subject == identities["candidate"]
                 and canonical(files) == canonical(payload["changes"]["files"]),
                 "current candidate identity, trees or observed changes differ from result")


def read_result(run_dir: Path, *, current: bool = False) -> dict:
    """Verify the full receipt. Optionally remeasure its live subjects."""
    try:
        return _read_result(Path(run_dir), current=current)
    except ReceiptError:
        raise
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise ReceiptError(f"unreadable result receipt: {exc}") from exc


def _read_result(run_dir: Path, *, current: bool) -> dict:
    _physical(run_dir, directory=True)
    raw_manifest = _bytes(run_dir / "manifest.json")
    manifest = _decode(raw_manifest, require_canonical=True)
    _require(_keys(manifest, MANIFEST_KEYS) and manifest["sealed"] is True
             and manifest["status"] in tuple(TERMINAL)
             and type(manifest["event_count"]) is int and manifest["event_count"] > 0
             and _digest(manifest["events_sha256"]) and _digest(manifest["sealed_sha256"]),
             "invalid terminal manifest")
    _header(manifest, run_dir)
    unhashed = {key: value for key, value in manifest.items() if key != "sealed_sha256"}
    _require(digest_bytes(canonical(unhashed)) == manifest["sealed_sha256"], "manifest digest changed")
    artifacts = manifest["artifacts"]
    _require(_keys(artifacts, set(FILES)), "invalid manifest artifacts")
    docs = {}
    for key, path in FILES.items():
        entry = artifacts[key]
        _require(_keys(entry, {"path", "sha256"}) and entry["path"] == path
                 and _digest(entry["sha256"]), "invalid artifact binding")
        raw = _bytes(run_dir / path)
        _require(digest_bytes(raw) == entry["sha256"], f"{key} digest changed")
        docs[key] = _decode(raw, require_canonical=True)
    bindings = manifest["bindings"]
    _require(_keys(bindings, {"tool", "child_runs_sha256"}) and bindings["tool"] == PIPELINE
             and _digest(bindings["child_runs_sha256"]), "invalid manifest bindings")
    payload = docs["result"]
    _validate_payload(run_dir, manifest, payload, docs["stages"], current=current)
    _require(bindings["child_runs_sha256"] == digest_bytes(canonical(payload["child_runs"])),
             "child run array digest changed")
    raw_log, count = _verify_log(run_dir, manifest, payload, docs["stages"])
    _require(manifest["event_count"] == count and manifest["events_sha256"] == digest_bytes(raw_log),
             "event log count or digest changed")
    if current:
        _current(manifest["params"], payload)
    _require(raw_manifest == _bytes(run_dir / "manifest.json"), "manifest changed during verification")
    return payload


def _atomic(path: Path, raw: bytes) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _sync_dir(run_dir: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(run_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise
    finally:
        os.close(fd)


def publish(run_dir: Path, envelope: dict, parts: dict) -> dict:
    """Publish the result under the caller's exclusive run lease."""
    from .run_store import append_event

    manifest = read_open_manifest(run_dir)
    payload = {"schema": RESULT, "envelope": envelope, **parts}
    stages = envelope["stages"]
    _require(all(not os.path.lexists(run_dir / name) for name in FILES.values()),
             "attempt already has a result artifact")
    raw = {"result": canonical(payload), "stages": canonical(stages)}
    manifest.update(status=next(kind for kind, verdict in TERMINAL.items() if verdict == envelope["verdict"]),
                    sealed=True, artifacts={key: {"path": name, "sha256": digest_bytes(raw[key])}
                                            for key, name in FILES.items()},
                    bindings={"tool": PIPELINE,
                              "child_runs_sha256": digest_bytes(canonical(parts["child_runs"]))})
    _validate_payload(run_dir, manifest, payload, stages, current=True)
    _current(manifest["params"], payload)
    for key, name in FILES.items():
        _atomic(run_dir / name, raw[key])
    append_event(run_dir, _terminal(manifest, payload))
    raw_log, count = _verify_log(run_dir, manifest, payload, stages)
    manifest.update(event_count=count, events_sha256=digest_bytes(raw_log))
    manifest["sealed_sha256"] = digest_bytes(canonical(manifest))
    _sync_dir(run_dir)
    _atomic(run_dir / "manifest.json", canonical(manifest))
    _sync_dir(run_dir)
    verified = read_result(run_dir)
    return {**verified["envelope"], "result_ref": {"schema": RESULT, "run_id": manifest["run_id"],
                                                 "path": FILES["result"],
                                                 "sha256": manifest["artifacts"]["result"]["sha256"]}}
