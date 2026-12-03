"""Change-impact capture planner and per-page provenance fingerprints.

Computes deterministic global and per-page fingerprints from PBIR source,
static resources/themes, referenced semantic model, and runtime capture state
(scale, viewport, Desktop/Bridge version, interaction state, readiness, and
cryptographically bound data-snapshot identity).

A cached page render may be reused ONLY when:
1. The baseline review bundle passes full cryptographic verification.
2. Both current and baseline carry a valid 64-hex ``data_snapshot_sha256``
   proving underlying rendered data identity (a ``COUNTROWS`` readiness probe
   alone NEVER authorizes reuse).
3. Both ``global_fingerprint`` (including runtime ``viewport`` and
   ``data_snapshot_sha256``) and that page's ``page_fingerprint`` match
   identically.
4. The baseline PNG on disk matches its sealed SHA-256 digest.

Perceptual/pixel hashes may label duplicate pixels for telemetry, NEVER
override a changed-source, changed-data, or unproven-state capture requirement.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any

from .evidence import digest as file_digest
from .pbir import IMAGE_EXTENSIONS, SOURCE_EXTENSIONS, _resolve_model_dir, report_context

SCHEMA = "vqs.capture-plan/1"
FINGERPRINT_SCHEMA = "vqs.page-fingerprints/1"
_HEX64 = frozenset("0123456789abcdef")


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


def _is_hex64(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in _HEX64 for c in value)


def _canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _resolve_data_snapshot(
    data_snapshot_sha256: str | None,
    readiness: Mapping[str, Any] | None,
) -> str | None:
    """Resolve and validate optional 64-hex data snapshot digest; fail closed on mismatch."""
    from_readiness: str | None = None
    if isinstance(readiness, Mapping) and readiness.get("data_snapshot_sha256") is not None:
        raw = readiness.get("data_snapshot_sha256")
        if not _is_hex64(raw):
            raise ValueError("readiness data_snapshot_sha256 must be a 64-hex digest")
        from_readiness = str(raw)
    if data_snapshot_sha256 is not None:
        if not _is_hex64(data_snapshot_sha256):
            raise ValueError("data_snapshot_sha256 must be a 64-hex digest")
        if from_readiness is not None and from_readiness != data_snapshot_sha256:
            raise ValueError("conflicting data_snapshot_sha256 values between argument and readiness")
        return data_snapshot_sha256
    return from_readiness


def _normalize_readiness(readiness: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if readiness is None:
        return None
    if not isinstance(readiness, Mapping):
        raise TypeError("readiness must be a JSON object or None")
    raw_scope = readiness.get("scope_echo")
    scope_norm: dict[str, Any] | None = None
    if isinstance(raw_scope, Mapping):
        scope_norm = {
            key: raw_scope.get(key)
            for key in ("model", "roles", "filters", "period")
            if key in raw_scope
        }
    elif raw_scope is not None:
        raise TypeError("readiness scope_echo must be a JSON object or None")
    return {
        "populated": bool(readiness.get("populated", False)),
        "rowcount": readiness.get("rowcount"),
        "data_rows": readiness.get("data_rows"),
        "query_hash": readiness.get("query_hash"),
        "probe_table": readiness.get("probe_table"),
        "scope_echo": scope_norm,
        "method": readiness.get("method"),
    }


def _normalize_interactions(interactions: Sequence[str] | None) -> list[str]:
    if interactions is None:
        return []
    if isinstance(interactions, (str, bytes)) or not isinstance(interactions, Sequence):
        raise TypeError("interactions must be a sequence of strings")
    out: list[str] = []
    for item in interactions:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("interaction identifier must be a non-empty string")
        out.append(item.strip())
    return sorted(out)


def _page_id_from_rel(rel: PureWindowsPath | Path) -> str | None:
    """Return page_id if rel lives strictly inside definition/pages/<page_id>/..."""
    parts = rel.parts
    if (len(parts) >= 4 and parts[0] == "definition" and parts[1] == "pages"
            and parts[2] not in ("", ".", "..")):
        return parts[2]
    return None


def compute_page_fingerprints(
    report: str | Path,
    *,
    scale: int = 2,
    state: str = "default",
    interactions: Sequence[str] | None = None,
    readiness: Mapping[str, Any] | None = None,
    data_snapshot_sha256: str | None = None,
    desktop_version: str | None = None,
    bridge_version: Sequence[int] | None = None,
    viewport: str | None = None,
    allow_unresolved_model: bool = False,
) -> dict[str, Any]:
    """Compute fail-closed global and per-page capture fingerprints."""
    if type(scale) is not int or scale not in (1, 2):
        raise ValueError(f"Capture scale must be 1 or 2, not {scale!r}")
    if not isinstance(state, str) or not state.strip():
        raise ValueError("Capture state must be a non-empty string")
    if desktop_version is not None and not isinstance(desktop_version, str):
        raise TypeError("desktop_version must be a string or None")
    if viewport is not None and not isinstance(viewport, str):
        raise TypeError("viewport must be a string or None")
    norm_bridge: list[int] | None = None
    if bridge_version is not None:
        if isinstance(bridge_version, (str, bytes)) or not isinstance(bridge_version, Sequence):
            raise TypeError("bridge_version must be a sequence of integers")
        norm_bridge = []
        for item in bridge_version:
            if type(item) is not int or item < 0:
                raise ValueError("bridge_version elements must be non-negative integers")
            norm_bridge.append(item)

    norm_readiness = _normalize_readiness(readiness)
    resolved_snapshot = _resolve_data_snapshot(data_snapshot_sha256, readiness)

    report_path = Path(report)
    if not report_path.is_dir() or is_link_or_junction(report_path):
        raise ValueError("report directory missing or symlinked")
    info = report_context(report_path, allow_unresolved_model=allow_unresolved_model)
    expected_pages = [page["id"] for page in info["pages"]]
    if not expected_pages:
        raise ValueError("report declares no pages")

    global_hasher = hashlib.sha256()
    page_hashers: dict[str, Any] = {pid: hashlib.sha256() for pid in expected_pages}
    report_resolved = report_path.resolve(strict=True)

    for path in sorted(
        report_path.rglob("*"),
        key=lambda p: (
            PureWindowsPath(p.relative_to(report_path).as_posix()),
            p.relative_to(report_path).as_posix(),
        ),
    ):
        if is_link_or_junction(path):
            raise ValueError(f"symlink or junction inside report: {path.name}")
        if not path.is_file():
            continue
        rel = path.relative_to(report_path)
        if ".pbi" in rel.parts:
            continue
        if not path.resolve(strict=True).is_relative_to(report_resolved):
            raise ValueError(f"report file escapes root: {rel.as_posix()}")
        suffix = path.suffix.lower()
        in_resources = "StaticResources" in rel.parts
        if not (suffix in SOURCE_EXTENSIONS or (in_resources and suffix in IMAGE_EXTENSIONS)):
            continue
        content = path.read_bytes()
        rel_posix = rel.as_posix()
        owner_page = _page_id_from_rel(rel)
        if owner_page is not None and owner_page in page_hashers:
            target = page_hashers[owner_page]
            target.update(rel_posix.encode("utf-8"))
            target.update(b"\0")
            target.update(content)
            target.update(b"\0")
        else:
            global_hasher.update(rel_posix.encode("utf-8"))
            global_hasher.update(b"\0")
            global_hasher.update(content)
            global_hasher.update(b"\0")

    model_dir, model_rule, _detail = _resolve_model_dir(report_path)
    if model_rule in ("model_reference_remote", "model_reference_unresolved") and not allow_unresolved_model:
        raise ValueError(f"cannot fingerprint unresolved model: {model_rule}")
    if model_dir is not None:
        if is_link_or_junction(model_dir):
            raise ValueError("semantic model directory is symlinked")
        model_resolved = model_dir.resolve(strict=True)
        for path in sorted(
            model_dir.rglob("*"),
            key=lambda p: (
                PureWindowsPath(p.relative_to(model_dir).as_posix()),
                p.relative_to(model_dir).as_posix(),
            ),
        ):
            if is_link_or_junction(path):
                raise ValueError(f"symlink or junction inside model: {path.name}")
            if not path.is_file():
                continue
            rel = path.relative_to(model_dir)
            if ".pbi" in rel.parts or path.suffix.lower() not in SOURCE_EXTENSIONS:
                continue
            if not path.resolve(strict=True).is_relative_to(model_resolved):
                raise ValueError(f"model file escapes root: {rel.as_posix()}")
            content = path.read_bytes()
            global_hasher.update(b"model\0")
            global_hasher.update(rel.as_posix().encode("utf-8"))
            global_hasher.update(b"\0")
            global_hasher.update(content)
            global_hasher.update(b"\0")

    global_source_sha256 = global_hasher.hexdigest()
    runtime_context = {
        "scale": scale,
        "state": state,
        "interactions": _normalize_interactions(interactions),
        "readiness": norm_readiness,
        "data_snapshot_sha256": resolved_snapshot,
        "desktop_version": desktop_version,
        "bridge_version": norm_bridge,
        "viewport": viewport,
    }
    runtime_context_sha256 = _canonical_sha256(runtime_context)
    global_fingerprint = _canonical_sha256({
        "schema": FINGERPRINT_SCHEMA,
        "global_source_sha256": global_source_sha256,
        "runtime_context_sha256": runtime_context_sha256,
    })

    pages: dict[str, str] = {}
    page_local: dict[str, str] = {}
    for pid in expected_pages:
        local_hex = page_hashers[pid].hexdigest()
        page_local[pid] = local_hex
        pages[pid] = _canonical_sha256({
            "global_fingerprint": global_fingerprint,
            "page_id": pid,
            "page_local_sha256": local_hex,
        })

    return {
        "schema": FINGERPRINT_SCHEMA,
        "source_sha256": info["source_sha256"],
        "global_source_sha256": global_source_sha256,
        "runtime_context_sha256": runtime_context_sha256,
        "global_fingerprint": global_fingerprint,
        "data_snapshot_sha256": resolved_snapshot,
        "viewport": viewport,
        "page_order": expected_pages,
        "page_local_sha256": page_local,
        "pages": pages,
    }


def _load_verified_baseline(baseline_bundle: str | Path) -> tuple[dict[str, Any] | None, str | None]:
    """Verify baseline bundle cryptographically and extract sealed page fingerprints."""
    from .review.bundle import verify as verify_bundle

    root = Path(baseline_bundle)
    if not root.is_dir() or is_link_or_junction(root):
        return None, "baseline_missing_or_symlinked"
    try:
        authority = verify_bundle(str(root))
    except (OSError, ValueError, TypeError):
        return None, "baseline_unverified"
    manifest_path = root / "capture-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, "baseline_manifest_unreadable"
    if not isinstance(manifest, dict):
        return None, "baseline_manifest_malformed"
    fps = manifest.get("page_fingerprints")
    if not isinstance(fps, dict) or fps.get("schema") != FINGERPRINT_SCHEMA:
        return None, "baseline_missing_fingerprints"
    global_fp = fps.get("global_fingerprint")
    pages_fp = fps.get("pages")
    if not _is_hex64(global_fp) or not isinstance(pages_fp, dict):
        return None, "baseline_fingerprints_malformed"
    page_images = manifest.get("page_images")
    files = manifest.get("files")
    if not isinstance(page_images, dict) or not isinstance(files, dict):
        return None, "baseline_manifest_malformed"
    cal = manifest.get("calibration")
    baseline_viewport = fps.get("viewport")
    if baseline_viewport is None and isinstance(cal, dict) and isinstance(cal.get("viewport"), str):
        baseline_viewport = cal["viewport"]
    return {
        "bundle_dir": str(root.resolve()),
        "bundle_sha256": authority["bundle_sha256"],
        "source_sha256": authority["source_sha256"],
        "global_fingerprint": global_fp,
        "global_source_sha256": fps.get("global_source_sha256"),
        "runtime_context_sha256": fps.get("runtime_context_sha256"),
        "data_snapshot_sha256": fps.get("data_snapshot_sha256"),
        "viewport": baseline_viewport,
        "pages": pages_fp,
        "page_images": page_images,
        "files": files,
        "calibration": cal,
    }, None


def plan_capture(
    report: str | Path,
    *,
    baseline_bundle: str | Path | None = None,
    scale: int = 2,
    state: str = "default",
    interactions: Sequence[str] | None = None,
    readiness: Mapping[str, Any] | None = None,
    data_snapshot_sha256: str | None = None,
    desktop_version: str | None = None,
    bridge_version: Sequence[int] | None = None,
    viewport: str | None = None,
    allow_unresolved_model: bool = False,
) -> dict[str, Any]:
    """Classify every report page as ``capture_required`` or ``reusable_verified``.

    Fail-closed guarantee:
    - Never reuses a page unless BOTH current and baseline carry a valid 64-hex
      ``data_snapshot_sha256`` (a ``COUNTROWS`` readiness probe alone never
      proves rendered data equality).
    - Never reuses across changed source, theme, model, viewport, scale,
      interaction state, Desktop/Bridge version, or tampered baseline bundles.
    """
    current = compute_page_fingerprints(
        report,
        scale=scale,
        state=state,
        interactions=interactions,
        readiness=readiness,
        data_snapshot_sha256=data_snapshot_sha256,
        desktop_version=desktop_version,
        bridge_version=bridge_version,
        viewport=viewport,
        allow_unresolved_model=allow_unresolved_model,
    )
    baseline: dict[str, Any] | None = None
    baseline_error: str | None = None
    if baseline_bundle is not None:
        baseline, baseline_error = _load_verified_baseline(baseline_bundle)

    decisions: dict[str, dict[str, Any]] = {}
    pages_to_capture: list[str] = []
    pages_reusable: list[str] = []

    current_snapshot = current["data_snapshot_sha256"]
    baseline_snapshot = baseline.get("data_snapshot_sha256") if baseline else None

    for page_id in current["page_order"]:
        fp = current["pages"][page_id]
        if baseline_bundle is None:
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "no_baseline",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        if baseline is None:
            decisions[page_id] = {
                "action": "capture_required",
                "reason": baseline_error or "baseline_unverified",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        if not _is_hex64(current_snapshot) or not _is_hex64(baseline_snapshot):
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "unproven_data_snapshot_identity",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        if current_snapshot != baseline_snapshot:
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "data_snapshot_changed",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        if baseline.get("viewport") != current.get("viewport"):
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "runtime_viewport_changed",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        if baseline["global_fingerprint"] != current["global_fingerprint"]:
            if baseline.get("global_source_sha256") != current["global_source_sha256"]:
                reason = "global_source_changed"
            else:
                reason = "runtime_or_readiness_state_changed"
            decisions[page_id] = {
                "action": "capture_required",
                "reason": reason,
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        prior_fp = baseline["pages"].get(page_id)
        if not _is_hex64(prior_fp):
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "page_not_in_baseline",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        if prior_fp != fp:
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "page_source_changed",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        image_name = baseline["page_images"].get(page_id)
        expected_sha = baseline["files"].get(image_name) if isinstance(image_name, str) else None
        if not isinstance(image_name, str) or not _is_hex64(expected_sha):
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "baseline_render_metadata_missing",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        image_path = Path(baseline["bundle_dir"]) / image_name
        if (is_link_or_junction(image_path)
                or image_path.resolve().parent != Path(baseline["bundle_dir"]).resolve()
                or not image_path.is_file()):
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "baseline_render_missing",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        try:
            actual_sha = file_digest(image_path)
        except (OSError, ValueError):
            actual_sha = ""
        if actual_sha != expected_sha:
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "baseline_render_mismatch",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        decisions[page_id] = {
            "action": "reusable_verified",
            "reason": "verified_fingerprint_match",
            "page_fingerprint": fp,
            "data_snapshot_sha256": current_snapshot,
            "carried_from_bundle_sha256": baseline["bundle_sha256"],
            "original_source_sha256": baseline["source_sha256"],
            "carried_from_page_fingerprint": prior_fp,
            "image_path": str(image_path),
            "image_name": image_name,
            "sha256": expected_sha,
        }
        pages_reusable.append(page_id)

    total = len(current["page_order"])
    if len(pages_to_capture) == total:
        strategy = "full_capture"
    elif not pages_to_capture:
        strategy = "reuse_all_verified"
    else:
        strategy = "incremental_partial_capture"

    return {
        "schema": SCHEMA,
        "source_sha256": current["source_sha256"],
        "strategy": strategy,
        "total_pages": total,
        "capture_count": len(pages_to_capture),
        "reused_count": len(pages_reusable),
        "pages_to_capture": pages_to_capture,
        "pages_reusable": pages_reusable,
        "data_snapshot_proven": _is_hex64(current_snapshot),
        "fingerprints": current,
        "baseline_bundle_sha256": baseline["bundle_sha256"] if baseline else None,
        "baseline_calibration": baseline["calibration"] if baseline else None,
        "baseline_error": baseline_error,
        "decisions": decisions,
    }


def validate_page_provenance(
    provenance: Any,
    *,
    expected_pages: Sequence[str],
    page_images: Mapping[str, str],
    files: Mapping[str, str],
    page_fingerprints: Any = None,
    manifest_source_sha256: str | None = None,
    bundle_sha256: str | None = None,
) -> list[str]:
    """Validate optional manifest ``page_provenance`` + fingerprint lineage fail-closed."""
    problems: list[str] = []
    if not isinstance(provenance, Mapping):
        return ["page_provenance is not an object"]
    expected_set = set(expected_pages)
    if set(provenance) != expected_set:
        problems.append("page_provenance keys differ from report pages")

    fp_pages: Mapping[str, Any] | None = None
    fp_snapshot: str | None = None
    if page_fingerprints is not None:
        if (not isinstance(page_fingerprints, Mapping)
                or page_fingerprints.get("schema") != FINGERPRINT_SCHEMA
                or not _is_hex64(page_fingerprints.get("global_fingerprint"))
                or not _is_hex64(page_fingerprints.get("global_source_sha256"))
                or not _is_hex64(page_fingerprints.get("runtime_context_sha256"))
                or not isinstance(page_fingerprints.get("pages"), Mapping)):
            problems.append("page_fingerprints malformed alongside page_provenance")
        else:
            if (manifest_source_sha256 is not None
                    and page_fingerprints.get("source_sha256") != manifest_source_sha256):
                problems.append("page_fingerprints source_sha256 contradicts manifest source")
            fp_pages = page_fingerprints["pages"]
            if set(fp_pages) != expected_set:
                problems.append("page_fingerprints pages differ from report pages")
            raw_snap = page_fingerprints.get("data_snapshot_sha256")
            if raw_snap is not None:
                if not _is_hex64(raw_snap):
                    problems.append("page_fingerprints data_snapshot_sha256 malformed")
                else:
                    fp_snapshot = str(raw_snap)

    for page_id, entry in provenance.items():
        if not isinstance(page_id, str) or page_id not in expected_set:
            problems.append(f"unexpected page_provenance entry: {page_id!r}")
            continue
        if not isinstance(entry, Mapping):
            problems.append(f"page_provenance entry malformed: {page_id}")
            continue
        origin = entry.get("origin")
        if origin not in ("fresh_capture", "carried_verified"):
            problems.append(f"unsupported page_provenance origin for {page_id}")
        page_fp = entry.get("page_fingerprint")
        if not _is_hex64(page_fp):
            problems.append(f"invalid page_fingerprint in page_provenance for {page_id}")
        elif fp_pages is not None and fp_pages.get(page_id) != page_fp:
            problems.append(f"page_provenance fingerprint contradicts page_fingerprints for {page_id}")
        image_name = page_images.get(page_id)
        expected_sha = files.get(image_name) if isinstance(image_name, str) else None
        if not _is_hex64(entry.get("sha256")) or entry.get("sha256") != expected_sha:
            problems.append(f"page_provenance sha256 mismatch for {page_id}")
        if origin == "carried_verified":
            carried_bundle = entry.get("carried_from_bundle_sha256")
            if not _is_hex64(carried_bundle):
                problems.append(f"carried page_provenance missing bundle digest: {page_id}")
            elif bundle_sha256 is not None and carried_bundle == bundle_sha256:
                problems.append(f"carried page_provenance is self-referential: {page_id}")
            if not _is_hex64(entry.get("original_source_sha256")):
                problems.append(f"carried page_provenance missing original source digest: {page_id}")
            carried_fp = entry.get("carried_from_page_fingerprint")
            if not _is_hex64(carried_fp) or carried_fp != page_fp:
                problems.append(f"carried page_provenance lineage fingerprint mismatch: {page_id}")
            snap = entry.get("data_snapshot_sha256")
            if not _is_hex64(snap):
                problems.append(f"carried page_provenance missing verified data_snapshot_sha256: {page_id}")
            elif fp_snapshot is not None and snap != fp_snapshot:
                problems.append(f"carried page_provenance data_snapshot_sha256 contradicts manifest: {page_id}")
            elif page_fingerprints is None:
                problems.append(f"carried page_provenance lacks page_fingerprints binding: {page_id}")
    return problems
