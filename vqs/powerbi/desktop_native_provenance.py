"""Conservative native-Save provenance for a *disposable*, local PBIP.

This is distinct from the default read-only, pre-open source-age gate.
A trusted native-save witness must be revalidated against live files, OS
process and Desktop Bridge state at every subsequent strict DAX/UIA call.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from vqs.powerbi.desktop_source import local_semantic_model, project_artifacts

SCHEMA = "vqs.native-desktop-saved-source/1"
_LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
_QNA_VERSION_RE = re.compile(r"^\d+(?:\.\d+){1,3}$")
_VALID_VISUAL_GROUP_MODES = frozenset({"ScaleMode", "ScrollMode"})
_HASH_CHUNK_BYTES = 65536
_CLOCK_SKEW_SECONDS = 5.0
_MAX_SAVE_DURATION_SECONDS = 300.0


def _finite_number(value: Any, label: str) -> float:
    """Convert an int/float (excluding bool) to a finite float without OverflowError."""
    if type(value) not in (int, float):
        raise ValueError(f"{label} must be a finite number")
    try:
        num = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} overflows float range") from exc
    if not math.isfinite(num):
        raise ValueError(f"{label} must be finite")
    return num


def _resolve_model_from_pbir_bytes(
    project: Path, report: Path, pbir_bytes: bytes,
) -> Path:
    """Resolve the declared local byPath semantic model from exact PBIR bytes."""
    try:
        info = _strict_json_load(pbir_bytes.decode("utf-8-sig"))
        dataset = info["datasetReference"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("report dataset reference unreadable") from exc
    if not isinstance(dataset, dict):
        raise TypeError("report dataset reference is not an object")
    if "byConnection" in dataset and "byPath" not in dataset:
        raise ValueError("native saved-source requires declared local byPath model")
    path = dataset.get("byPath")
    if not isinstance(path, dict) or not isinstance(path.get("path"), str):
        raise TypeError("local dataset reference missing byPath")
    value = path["path"].replace("\\", "/")
    if not value.strip() or value.startswith("/") or ":" in value:
        raise ValueError("invalid or absolute byPath dataset reference")
    target = report.joinpath(*value.split("/"))
    if target.is_symlink():
        raise ValueError("dataset byPath is symlinked")
    try:
        resolved = target.resolve(strict=True)
        parent = project.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("local byPath semantic model missing") from exc
    if (resolved.parent != parent or not resolved.is_dir()
            or not resolved.name.endswith(".SemanticModel")):
        raise ValueError("dataset byPath escapes project or is not a semantic-model directory")
    return resolved


def _iter_project_files(wrapper: Path, report: Path, model: Path) -> list[Path]:
    files = [wrapper]
    for root in (report, model):
        for path in root.rglob("*"):
            if path.is_symlink():
                raise ValueError("symlink inside native source")
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if ".pbi" in relative.parts:
                continue  # Microsoft volatile state and ABF cache, not PBIR/TMDL source.
            if root == model and path.name == ".platform":
                continue
            files.append(path)
    return files


def source_files(project: Path) -> list[Path]:
    wrapper, report = project_artifacts(project)
    model, reference = local_semantic_model(project, report, wrapper)
    if reference != "byPath_source_checked" or model is None:
        raise ValueError("native saved-source requires declared local byPath model")
    return sorted(
        _iter_project_files(wrapper, report, model),
        key=lambda path: path.relative_to(project).as_posix(),
    )


def _snapshot_project(
    project: Path,
    *,
    before_manifest: Mapping[str, Any] | None = None,
    collect_bytes: bool = False,
) -> tuple[
    Path, Path, Path, str,
    dict[str, dict[str, int | str]],
    dict[str, bytes],
]:
    """Read definition.pbir once to bind model selection and inventory; stream-hash files.

    When ``collect_bytes`` is False (inventory-only ``snapshot()``), files are hashed in
    64 KiB chunks with zero full-file buffering. When ``collect_bytes`` is True, bytes are
    retained ONLY for core metadata files and files whose content hash differs from
    ``before_manifest`` (or newly added inspectable files).
    """
    wrapper, report = project_artifacts(project)
    pbir = report / "definition.pbir"
    if pbir.is_symlink() or not pbir.is_file():
        raise ValueError("native saved-source requires declared local byPath model")
    with pbir.open("rb") as stream:
        pbir_bytes = stream.read()
        pbir_stat = os.fstat(stream.fileno())
    model = _resolve_model_from_pbir_bytes(project, report, pbir_bytes)
    pbir_resolved = pbir.resolve(strict=True)
    wrapper_rel = wrapper.relative_to(project).as_posix()
    pbir_rel = pbir.relative_to(project).as_posix()
    pbism_rel = (model / "definition.pbism").relative_to(project).as_posix()
    always_retain = {wrapper_rel, pbir_rel, pbism_rel}

    files = sorted(
        _iter_project_files(wrapper, report, model),
        key=lambda path: path.relative_to(project).as_posix(),
    )
    manifest: dict[str, dict[str, int | str]] = {}
    retained: dict[str, bytes] = {}
    for path in files:
        rel = path.relative_to(project).as_posix()
        if path.resolve(strict=True) == pbir_resolved:
            manifest[rel] = {
                "sha256": hashlib.sha256(pbir_bytes).hexdigest(),
                "size": len(pbir_bytes),
                "mtime_ns": pbir_stat.st_mtime_ns,
            }
            if collect_bytes:
                retained[rel] = pbir_bytes
            continue
        prior_entry = (before_manifest.get(rel)
                       if isinstance(before_manifest, Mapping) else None)
        prior_sha = (prior_entry.get("sha256")
                     if isinstance(prior_entry, Mapping) else None)
        may_inspect = collect_bytes and (
            rel in always_retain
            or _is_native_visual_json(rel)
            or _is_registered_resource_json(rel)
            or _is_model_tmdl(rel, model.name)
            or _qna_culture_locale(rel, model.name) is not None
        )
        hasher = hashlib.sha256()
        size = 0
        buf = bytearray() if may_inspect else None
        with path.open("rb") as stream:
            while chunk := stream.read(_HASH_CHUNK_BYTES):
                hasher.update(chunk)
                size += len(chunk)
                if buf is not None:
                    buf.extend(chunk)
            info = os.fstat(stream.fileno())
        digest = hasher.hexdigest()
        manifest[rel] = {
            "sha256": digest,
            "size": size,
            "mtime_ns": info.st_mtime_ns,
        }
        if buf is not None and (rel in always_retain or digest != prior_sha):
            retained[rel] = bytes(buf)
        del buf
    return wrapper, report, model, "byPath_source_checked", manifest, retained


def snapshot(project: Path) -> dict[str, dict[str, int | str]]:
    return _snapshot_project(project, collect_bytes=False)[4]


def content_identity(rows: Mapping[str, Any]) -> dict[str, tuple[str, int]]:
    """Content identity of a source inventory: sha256 and size only.

    ``snapshot`` also records ``mtime_ns`` so a Save witness can prove
    chronology, but a *content* comparison must ignore it: Power BI
    Desktop re-writing identical PBIR bytes, or any touch/copy/restore
    between two snapshots, changes only the timestamp and would
    otherwise abort a genuine capture as "source changed".
    """
    out: dict[str, tuple[str, int]] = {}
    for rel, info in rows.items():
        if not isinstance(rel, str) or not isinstance(info, Mapping):
            raise TypeError("malformed source inventory")
        digest, size = info.get("sha256"), info.get("size")
        if not isinstance(digest, str) or len(digest) != 64 or (
                any(c not in "0123456789abcdef" for c in digest)
                or type(size) is not int or size < 0):
            raise ValueError("invalid source file fingerprint")
        out[rel] = (digest, size)
    return out


def _metadata_pair(project: Path) -> list[Path]:
    wrapper, report = project_artifacts(project)
    files = [wrapper, report / "definition.pbir"]
    model, reference = local_semantic_model(project, report, wrapper)
    if reference == "byPath_source_checked" and model is not None:
        pbism = model / "definition.pbism"
        if pbism.is_file() and not pbism.is_symlink():
            files.append(pbism)
    return files


def metadata_source(project: Path) -> dict[str, str]:
    return {
        path.relative_to(project).as_posix(): path.read_bytes().decode("utf-8")
        for path in _metadata_pair(project)
    }


def _equivalent_json(before: str, after: str) -> bool:
    try:
        original = _strict_json_load(before)
        saved = _strict_json_load(after)
    except (ValueError, TypeError):
        return False
    if not isinstance(original, dict) or not isinstance(saved, dict):
        return False
    original.pop("$schema", None)
    saved.pop("$schema", None)
    return (
        json.dumps(original, sort_keys=True, separators=(",", ":"),
                   ensure_ascii=False, allow_nan=False)
        == json.dumps(saved, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)
    )


def _is_native_visual_json(rel: str) -> bool:
    """Limit semantic-equivalence exceptions to native PBIR visual definitions."""
    parts = Path(rel).parts
    return (len(parts) == 7 and parts[0].endswith(".Report")
            and parts[1:3] == ("definition", "pages")
            and parts[4] == "visuals" and parts[-1] == "visual.json"
            and parts[3] not in ("", ".", "..")
            and parts[5] not in ("", ".", ".."))


def _is_registered_resource_json(rel: str) -> bool:
    """Limit resource JSON equivalence to report RegisteredResources JSON files."""
    parts = Path(rel).parts
    return (len(parts) == 4 and parts[0].endswith(".Report")
            and parts[1:3] == ("StaticResources", "RegisteredResources")
            and parts[-1].endswith(".json")
            and parts[-1] not in (".json", ".", ".."))


def _is_model_tmdl(rel: str, model_dir_name: str) -> bool:
    parts = Path(rel).parts
    return parts == (model_dir_name, "definition", "model.tmdl")


def _qna_culture_locale(rel: str, model_dir_name: str) -> str | None:
    parts = Path(rel).parts
    if (len(parts) != 4 or parts[0] != model_dir_name
            or parts[1:3] != ("definition", "cultures")
            or not parts[3].endswith(".tmdl")):
        return None
    locale = parts[3][:-5]
    return locale if _LOCALE_RE.fullmatch(locale) else None


def _strict_json_load(source: str) -> Any:
    """Parse JSON while rejecting duplicate keys and NaN/Infinity constants."""
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in pairs:
            if key in out:
                raise ValueError("duplicate JSON key in PBIR source")
            out[key] = value
        return out

    def reject_constant(value: str) -> None:
        raise ValueError("non-JSON constant " + value)

    return json.loads(source, object_pairs_hook=unique,
                      parse_constant=reject_constant)


def _is_valid_visual_group(value: Any) -> bool:
    """Validate a PBIR visualContainer visualGroup object (group-only container)."""
    if not isinstance(value, dict):
        return False
    display_name = value.get("displayName")
    if not isinstance(display_name, str) or not display_name:
        return False
    return value.get("groupMode") in _VALID_VISUAL_GROUP_MODES


def _strict_json_semantics(source: str, *, require_visual: bool = True) -> str:
    """Prevent duplicate-key/NaN JSON from faking semantic equivalence."""
    obj = _strict_json_load(source)
    if not isinstance(obj, dict):
        raise TypeError("PBIR JSON definition is not a JSON object")
    if require_visual:
        has_visual = "visual" in obj
        has_group = "visualGroup" in obj
        if has_visual and has_group:
            raise TypeError("PBIR container cannot declare both visual and visualGroup")
        if has_visual:
            if not isinstance(obj["visual"], dict):
                raise TypeError("PBIR visual object absent or malformed")
        elif has_group:
            if not _is_valid_visual_group(obj["visualGroup"]):
                raise TypeError("PBIR visualGroup object is malformed")
        else:
            raise TypeError("PBIR visual object absent")
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def _presave_visual_display_renames(
    visual_before: Mapping[str, str],
    before: Mapping[str, Any],
) -> set[tuple[str, str, str]]:
    """Extract (Entity, Property, displayName) tuples from hash-verified pre-Save visuals."""
    renames: set[tuple[str, str, str]] = set()
    for rel, raw in visual_before.items():
        prior = before.get(rel)
        if not isinstance(prior, Mapping):
            raise TypeError("pre-Save visual missing from before manifest")
        encoded = raw.encode("utf-8")
        if (hashlib.sha256(encoded).hexdigest() != prior.get("sha256")
                or len(encoded) != prior.get("size")):
            raise ValueError("pre-Save visual text does not match prior content hash")
        doc = _strict_json_load(raw)
        if not isinstance(doc, dict):
            raise TypeError("pre-Save visual definition is not a JSON object")
        has_visual = "visual" in doc
        has_group = "visualGroup" in doc
        if has_visual and has_group:
            raise TypeError("pre-Save visual container cannot declare both visual and visualGroup")
        if not has_visual and has_group:
            if not _is_valid_visual_group(doc["visualGroup"]):
                raise TypeError("pre-Save visualGroup object is malformed")
            continue
        visual = doc.get("visual")
        if not isinstance(visual, dict):
            raise TypeError("pre-Save visual object is missing or malformed")
        if "query" not in visual:
            continue
        query = visual.get("query")
        if not isinstance(query, dict):
            raise TypeError("pre-Save visual query is malformed")
        if "queryState" not in query:
            continue
        query_state = query.get("queryState")
        if not isinstance(query_state, dict):
            raise TypeError("pre-Save visual queryState is malformed")
        for role_spec in query_state.values():
            if not isinstance(role_spec, dict):
                raise TypeError("pre-Save visual role definition is malformed")
            if "projections" not in role_spec:
                continue
            projections = role_spec.get("projections")
            if not isinstance(projections, list):
                raise TypeError("pre-Save visual projections is malformed")
            for proj in projections:
                if not isinstance(proj, dict):
                    raise TypeError("pre-Save visual projection is malformed")
                display = proj.get("displayName")
                field = proj.get("field")
                if not isinstance(display, str) or not display or not isinstance(field, dict):
                    continue
                for kind in ("Column", "Measure", "HierarchyLevel"):
                    spec = field.get(kind)
                    if not isinstance(spec, dict):
                        continue
                    prop = spec.get("Property")
                    expr = spec.get("Expression")
                    if not isinstance(expr, dict):
                        continue
                    source_ref = expr.get("SourceRef")
                    if not isinstance(source_ref, dict):
                        continue
                    entity = source_ref.get("Entity")
                    if (isinstance(entity, str) and entity
                            and isinstance(prop, str) and prop):
                        renames.add((entity, prop, display))
    return renames


def _verify_presave_qna_enabled(
    project: Path,
    model: Path,
    before: Mapping[str, Any],
    current: Mapping[str, Any],
    current_bytes: Mapping[str, bytes],
    metadata_pre: Mapping[str, str],
) -> None:
    """Require strict boolean qnaEnabled=true in pre-Save definition.pbism."""
    pbism = model / "definition.pbism"
    pbism_rel = pbism.relative_to(project).as_posix()
    if pbism_rel not in before or pbism_rel not in current:
        raise ValueError("added Q&A culture requires pre-Save definition.pbism")
    if pbism_rel in metadata_pre:
        raw_pbism = metadata_pre[pbism_rel]
    elif before[pbism_rel]["sha256"] == current[pbism_rel]["sha256"]:
        raw_pbism = current_bytes[pbism_rel].decode("utf-8")
    else:
        raise ValueError("changed definition.pbism missing pre-Save metadata snapshot")
    encoded = raw_pbism.encode("utf-8")
    if (hashlib.sha256(encoded).hexdigest() != before[pbism_rel]["sha256"]
            or len(encoded) != before[pbism_rel]["size"]):
        raise ValueError("pre-Save definition.pbism fingerprint mismatch")
    doc = _strict_json_load(raw_pbism)
    if not isinstance(doc, dict):
        raise TypeError("pre-Save definition.pbism is not a JSON object")
    settings = doc.get("settings")
    if not isinstance(settings, dict) or settings.get("qnaEnabled") is not True:
        raise ValueError("added Q&A culture requires pre-Save qnaEnabled: true in definition.pbism")


def _verify_qna_visual_column_rename_culture(
    content: str,
    locale: str,
    allowed_renames: set[tuple[str, str, str]],
) -> None:
    """Accept ONLY Desktop's auto-generated Q&A PowerBI.VisualColumnRename culture TMDL."""
    lines = content.replace("\r\n", "\n").splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx >= len(lines) or lines[idx] != f"cultureInfo {locale}":
        raise ValueError("culture TMDL header does not match expected locale")
    idx += 1
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx >= len(lines) or lines[idx] != "\tlinguisticMetadata =":
        raise ValueError("culture TMDL contains unexpected properties outside linguisticMetadata")
    idx += 1
    json_lines: list[str] = []
    while idx < len(lines) and lines[idx].startswith("\t\t\t"):
        json_lines.append(lines[idx][3:])
        idx += 1
    if not json_lines:
        raise ValueError("culture TMDL linguisticMetadata payload is empty")
    if idx >= len(lines) or lines[idx] != "\t\tcontentType: json":
        raise ValueError("culture TMDL missing strict contentType: json trailer")
    idx += 1
    if any(line.strip() for line in lines[idx:]):
        raise ValueError("culture TMDL has unexpected trailing content")
    payload = _strict_json_load("\n".join(json_lines))
    if not isinstance(payload, dict):
        raise TypeError("culture linguisticMetadata is not a JSON object")
    if not set(payload).issubset({"Version", "Language", "Entities"}):
        raise ValueError("culture linguisticMetadata has unexpected top-level keys")
    if "Version" in payload:
        version = payload["Version"]
        if not isinstance(version, str) or not _QNA_VERSION_RE.fullmatch(version):
            raise ValueError("culture linguisticMetadata Version must be a dotted numeric string")
    if payload.get("Language") != locale:
        raise ValueError("culture linguisticMetadata language mismatch")
    entities = payload.get("Entities")
    if not isinstance(entities, dict) or not entities:
        raise ValueError("culture linguisticMetadata has no generated entities")
    for entity_obj in entities.values():
        if not isinstance(entity_obj, dict) or set(entity_obj) != {"Definition", "State", "Terms"}:
            raise ValueError("culture linguisticMetadata entity shape is unexpected")
        if entity_obj["State"] != "Generated":
            raise ValueError("culture linguisticMetadata entity is not auto-generated")
        definition = entity_obj["Definition"]
        if not isinstance(definition, dict) or set(definition) != {"Binding"}:
            raise ValueError("culture linguisticMetadata entity binding is invalid")
        binding = definition["Binding"]
        if not isinstance(binding, dict) or set(binding) != {"ConceptualEntity", "ConceptualProperty"}:
            raise ValueError("culture linguisticMetadata binding keys are invalid")
        entity_name = binding["ConceptualEntity"]
        prop_name = binding["ConceptualProperty"]
        if not isinstance(entity_name, str) or not entity_name or not isinstance(prop_name, str) or not prop_name:
            raise ValueError("culture linguisticMetadata binding target is empty")
        terms = entity_obj["Terms"]
        if not isinstance(terms, list) or not terms:
            raise ValueError("culture linguisticMetadata entity has no terms")
        for term_entry in terms:
            if not isinstance(term_entry, dict) or len(term_entry) != 1:
                raise ValueError("culture linguisticMetadata term entry is malformed")
            term_text, term_meta = next(iter(term_entry.items()))
            if not isinstance(term_text, str) or not term_text or not isinstance(term_meta, dict):
                raise ValueError("culture linguisticMetadata term metadata is malformed")
            if not set(term_meta).issubset({"State", "Source", "Weight"}):
                raise ValueError("culture linguisticMetadata term has unexpected keys")
            if "Weight" in term_meta:
                weight = _finite_number(term_meta["Weight"], "culture linguisticMetadata Weight")
                if not 0.0 <= weight <= 1.0:
                    raise ValueError("culture linguisticMetadata Weight out of [0, 1] range")
            if term_meta.get("State") != "Suggested":
                raise ValueError("culture linguisticMetadata term is not Suggested")
            if term_meta.get("Source") != {"Type": "External", "Agent": "PowerBI.VisualColumnRename"}:
                raise ValueError("culture linguisticMetadata term was not generated by VisualColumnRename")
            if (entity_name, prop_name, term_text) not in allowed_renames:
                raise ValueError("culture linguisticMetadata term does not match a pre-Save PBIR displayName")


def _verify_model_tmdl_culture_ref_append_only(
    before_text: str,
    after_text: str,
    added_locales: set[str],
) -> None:
    """Ensure model.tmdl changed ONLY by appending ref cultureInfo <locale> for verified cultures."""
    if not added_locales:
        raise ValueError("model.tmdl changed without a verified Q&A culture addition")
    before_lines = before_text.replace("\r\n", "\n").splitlines()
    after_lines = after_text.replace("\r\n", "\n").splitlines()
    while before_lines and not before_lines[-1].strip():
        before_lines.pop()
    if len(after_lines) < len(before_lines) or after_lines[:len(before_lines)] != before_lines:
        raise ValueError("native Save altered existing lines in model.tmdl")
    appended = [line for line in after_lines[len(before_lines):] if line.strip()]
    expected = {f"ref cultureInfo {locale}" for locale in added_locales}
    if not appended or set(appended) != expected or len(appended) != len(expected):
        raise ValueError("native Save added unexpected lines to model.tmdl")


def verify(
    project: Path, pid: int, created: float,
    witness: Mapping[str, Any],
    *,
    observed_now: float | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Fail closed on stale files, different PIDs, substantive Save changes."""
    details: dict[str, Any] = {}
    try:
        before = witness.get("manifest_before")
        after = witness.get("manifest_after")
        if not isinstance(before, Mapping) or not isinstance(after, Mapping):
            raise TypeError("missing complete source inventories")
        wrapper, report, model, reference, current, current_bytes = _snapshot_project(
            project, before_manifest=before, collect_bytes=True,
        )
        if witness.get("schema") != SCHEMA:
            raise ValueError("missing native-save receipt schema")
        if witness.get("desktop_pid") != pid:
            raise ValueError("native-save witness PID differs")
        if (witness.get("pbip") != str(wrapper.resolve()) or
                witness.get("report") != str(report.resolve()) or
                witness.get("model") != str(model.resolve())):
            raise ValueError("native-save witness path/model differs")
        now_epoch = _finite_number(
            time.time() if observed_now is None else observed_now,
            "trusted observation epoch",
        )
        created_epoch = _finite_number(created, "process creation epoch")
        witness_created = _finite_number(
            witness.get("process_created"), "native-save witness process_created",
        )
        if abs(witness_created - created_epoch) > .2:
            raise ValueError("native-save witness process start differs")
        control = witness.get("native_save_control")
        if (not isinstance(control, Mapping) or
                control.get("method") != "InvokePattern" or
                control.get("automation_id") != "save" or
                control.get("button") != "Save" or
                control.get("pid") != pid or
                control.get("window") != wrapper.stem):
            raise ValueError("native Save UIA control not corroborated")
        start_epoch = _finite_number(
            witness.get("save_start_epoch"), "native-save save_start_epoch",
        )
        end_epoch = _finite_number(
            witness.get("saved_observed_epoch"), "native-save saved_observed_epoch",
        )
        if not created_epoch <= start_epoch <= end_epoch <= now_epoch + _CLOCK_SKEW_SECONDS:
            raise ValueError("native-save action chronology invalid or in the future")
        if end_epoch - start_epoch > _MAX_SAVE_DURATION_SECONDS:
            raise ValueError("native-save window exceeds maximum bounded duration")
        if witness.get("unsaved_before") is not True or (
                witness.get("unsaved_after") is not False):
            raise ValueError("native-save state transition is not proved")
        removed_files = set(before) - set(current)
        added_files = sorted(set(current) - set(before))
        if dict(after) != current or removed_files:
            raise ValueError("source hashes, timestamps or file set drifted since Save")
        for rel, old in before.items():
            if not isinstance(old, Mapping) or set(old) != {
                    "sha256", "size", "mtime_ns"}:
                raise ValueError("native-save before inventory malformed")
            if type(old["mtime_ns"]) is not int:
                raise ValueError("native-save before mtime_ns must be int")
            old_mtime = _finite_number(old["mtime_ns"], "before mtime_ns") / 1e9
            if old_mtime > created_epoch + 1:
                raise ValueError("source changed after launch before native Save")
        metadata_pre = witness.get("metadata_before")
        metadata_post = witness.get("metadata_after")
        wrapper_rel = wrapper.relative_to(project).as_posix()
        pbir_rel = (report / "definition.pbir").relative_to(project).as_posix()
        pbism_rel = (model / "definition.pbism").relative_to(project).as_posix()
        required_metadata = {wrapper_rel, pbir_rel}
        allowed_metadata = set(required_metadata)
        if pbism_rel in current:
            allowed_metadata.add(pbism_rel)
        current_metadata = {
            rel: current_bytes[rel].decode("utf-8")
            for rel in allowed_metadata
            if rel in current_bytes
        }
        if (not isinstance(metadata_pre, Mapping) or
                not isinstance(metadata_post, Mapping) or
                set(metadata_pre) != set(metadata_post) or
                not required_metadata.issubset(set(metadata_pre)) or
                not set(metadata_pre).issubset(allowed_metadata)):
            raise ValueError("native Save metadata files/contents changed")
        recorded_metadata = set(metadata_pre)
        for rel in recorded_metadata:
            if (not isinstance(metadata_pre[rel], str) or
                    not isinstance(metadata_post[rel], str) or
                    metadata_post[rel] != current_metadata.get(rel) or
                    hashlib.sha256(metadata_pre[rel].encode("utf-8")).hexdigest()
                    != before[rel]["sha256"] or
                    hashlib.sha256(metadata_post[rel].encode("utf-8")).hexdigest()
                    != after[rel]["sha256"]):
                raise ValueError("native Save metadata fingerprints inconsistent")
        visual_before = witness.get("visual_json_before", {})
        if not isinstance(visual_before, Mapping) or (
                any(not isinstance(k, str) or not _is_native_visual_json(k)
                    or k not in current or not isinstance(v, str)
                    for k, v in visual_before.items())):
            raise ValueError("invalid pre-Save native PBIR visual snapshots")
        resource_before = witness.get("registered_resource_json_before", {})
        if not isinstance(resource_before, Mapping) or (
                any(not isinstance(k, str) or not _is_registered_resource_json(k)
                    or k not in current or not isinstance(v, str)
                    for k, v in resource_before.items())):
            raise ValueError("invalid pre-Save registered resource snapshots")
        model_tmdl_before = witness.get("model_tmdl_before", {})
        if not isinstance(model_tmdl_before, Mapping) or (
                any(not isinstance(k, str) or not _is_model_tmdl(k, model.name)
                    or k not in current or not isinstance(v, str)
                    for k, v in model_tmdl_before.items())):
            raise ValueError("invalid pre-Save model.tmdl snapshots")

        added_qna_locales: set[str] = set()
        added_qna_cultures: list[str] = []
        if added_files:
            _verify_presave_qna_enabled(
                project, model, before, current, current_bytes, metadata_pre,
            )
            allowed_renames = _presave_visual_display_renames(visual_before, before)
            for rel in added_files:
                locale = _qna_culture_locale(rel, model.name)
                if locale is None:
                    raise ValueError("native Save added unexpected file outside verified Q&A culture")
                if type(current[rel]["mtime_ns"]) is not int:
                    raise ValueError("added culture mtime_ns must be int")
                mtime = _finite_number(current[rel]["mtime_ns"], "added culture mtime_ns") / 1e9
                if not (start_epoch - 2 <= mtime <= end_epoch + 2):
                    raise ValueError("added culture file timestamp outside witnessed native Save interval")
                _verify_qna_visual_column_rename_culture(
                    current_bytes[rel].decode("utf-8"),
                    locale,
                    allowed_renames,
                )
                added_qna_locales.add(locale)
                added_qna_cultures.append(rel)

        changed = []
        semantically_identical_visuals = []
        semantically_identical_resources = []
        qna_model_ref_updates = []
        for rel, info in current.items():
            if rel in added_qna_cultures:
                continue
            prior = before[rel]
            file_changed = prior["sha256"] != info["sha256"]
            if file_changed:
                if rel in recorded_metadata:
                    if not _equivalent_json(metadata_pre[rel], metadata_post[rel]):
                        raise ValueError("native Save modified metadata semantics")
                    changed.append(rel)
                elif _is_native_visual_json(rel):
                    snapshot_before = visual_before.get(rel)
                    if not isinstance(snapshot_before, str):
                        raise ValueError("changed visual missing pre-Save bytes")
                    raw_before = snapshot_before.encode("utf-8")
                    if (hashlib.sha256(raw_before).hexdigest() != prior["sha256"]
                            or len(raw_before) != prior["size"]):
                        raise ValueError("pre-Save visual text does not match prior content hash")
                    if _strict_json_semantics(snapshot_before) != _strict_json_semantics(
                            current_bytes[rel].decode("utf-8")):
                        raise ValueError("native Save changed visual JSON meaning")
                    semantically_identical_visuals.append(rel)
                elif _is_registered_resource_json(rel):
                    snapshot_before = resource_before.get(rel)
                    if not isinstance(snapshot_before, str):
                        raise ValueError("changed registered resource missing pre-Save bytes")
                    raw_before = snapshot_before.encode("utf-8")
                    if (hashlib.sha256(raw_before).hexdigest() != prior["sha256"]
                            or len(raw_before) != prior["size"]):
                        raise ValueError("pre-Save registered resource does not match prior content hash")
                    if _strict_json_semantics(
                            snapshot_before, require_visual=False,
                    ) != _strict_json_semantics(
                            current_bytes[rel].decode("utf-8"),
                            require_visual=False,
                    ):
                        raise ValueError("native Save changed registered resource JSON meaning")
                    semantically_identical_resources.append(rel)
                elif _is_model_tmdl(rel, model.name) and added_qna_locales:
                    snapshot_before = model_tmdl_before.get(rel)
                    if not isinstance(snapshot_before, str):
                        raise ValueError("changed model.tmdl missing pre-Save bytes")
                    raw_before = snapshot_before.encode("utf-8")
                    if (hashlib.sha256(raw_before).hexdigest() != prior["sha256"]
                            or len(raw_before) != prior["size"]):
                        raise ValueError("pre-Save model.tmdl does not match prior content hash")
                    _verify_model_tmdl_culture_ref_append_only(
                        snapshot_before,
                        current_bytes[rel].decode("utf-8"),
                        added_qna_locales,
                    )
                    qna_model_ref_updates.append(rel)
                else:
                    raise ValueError("native Save changed report/model source content")
            if type(info["mtime_ns"]) is not int:
                raise ValueError("current mtime_ns must be int")
            mtime = _finite_number(info["mtime_ns"], "current mtime_ns") / 1e9
            if file_changed:
                if not (start_epoch - 2 <= mtime <= end_epoch + 2):
                    raise ValueError("changed source timestamp outside witnessed native Save interval")
            elif mtime > created_epoch + 1 and not (
                    start_epoch - 2 <= mtime <= end_epoch + 2):
                raise ValueError("source changed outside witnessed native Save interval")
        if added_qna_locales and not qna_model_ref_updates:
            raise ValueError("added Q&A culture lacks matching model.tmdl reference update")
        details = {
            "native_save_witness_verified": True,
            "saved_source_file_count": len(current),
            "saved_metadata_only_byte_changes": changed,
            "saved_semantically_equivalent_visual_changes": semantically_identical_visuals,
            "saved_semantically_equivalent_resource_changes": semantically_identical_resources,
            "saved_qna_visual_column_rename_cultures": added_qna_cultures,
            "saved_qna_model_culture_ref_updates": qna_model_ref_updates,
            "local_model_reference": reference,
        }
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        return False, str(exc), {}
    return True, ("native UIA Save, Bridge clean state, unchanged semantic model "
                  "and byte- or strictly semantic-equivalent PBIR source bound"), details
