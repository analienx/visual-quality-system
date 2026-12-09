"""Change-impact capture planner and per-page provenance fingerprints.

Computes deterministic global and per-page fingerprints from PBIR source,
static resources/themes, referenced semantic model, and runtime capture state
(scale, measured viewport, Desktop/Bridge version, interaction state,
readiness, and an independently attested data-snapshot identity).

A cached page render may be reused across revisions ONLY when:
1. The baseline review bundle passes full cryptographic verification, including
   recomputed fingerprint-chain integrity.
2. Both current and baseline carry an independently attested
   ``data_snapshot_attestation`` (schema ``vqs.data-snapshot-attestation/1``)
   emitted by the modeling port and verified both pre- and post-capture.
   Bare caller-supplied 64-hex strings and ``COUNTROWS`` readiness probes
   NEVER authorize cross-revision screenshot reuse.
3. Both current and baseline carry a non-empty measured runtime ``viewport``
   and matching ``global_fingerprint`` and ``page_fingerprint``.
4. The baseline PNG on disk matches its sealed SHA-256 digest.

Perceptual/pixel hashes may label duplicate pixels for telemetry, NEVER
override a changed-source, changed-data, or unproven-state capture requirement.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any

from .evidence import digest as file_digest
from .pbir import IMAGE_EXTENSIONS, SOURCE_EXTENSIONS, _resolve_model_dir, report_context

SCHEMA = "vqs.capture-plan/1"
FINGERPRINT_SCHEMA = "vqs.page-fingerprints/1"
SNAPSHOT_ATTESTATION_SCHEMA = "vqs.data-snapshot-attestation/1"
RUN_CAPTURE_RECEIPT_SCHEMA = "vqs.run-capture-receipt/1"
_PROCESS_RECEIPT_KEY: bytes = secrets.token_bytes(32)
_HEX64 = frozenset("0123456789abcdef")
_TRUSTED_SNAPSHOT_METHODS = frozenset({
    "dax-model-table-checksums-v1",
    "tabular-metadata-and-table-checksums-v1",
})
_DEFAULT_ATTESTATION_MAX_AGE_SECONDS = 3600
_DEFAULT_MAX_FUTURE_SKEW_SECONDS = 60
_ATTESTATION_CORE_FIELDS = (
    "schema",
    "snapshot_sha256",
    "method",
    "model",
    "desktop_pid",
    "source_sha256",
    "attested_by",
)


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


def _parse_utc_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if not raw.endswith(("Z", "+00:00", "-00:00")):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_snapshot_attestation(
    value: Any,
    *,
    expected_pid: int | None = None,
    expected_source_sha256: str | None = None,
    expected_model: str | None = None,
    check_freshness: bool = True,
    max_age_seconds: int = _DEFAULT_ATTESTATION_MAX_AGE_SECONDS,
    max_future_skew_seconds: int = _DEFAULT_MAX_FUTURE_SKEW_SECONDS,
    reference_utc: datetime | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate a modeling-port data snapshot record (method allowlist + UTC freshness)."""
    if not isinstance(value, Mapping):
        return None, "data_snapshot_attestation must be a JSON object"
    if value.get("schema") != SNAPSHOT_ATTESTATION_SCHEMA:
        return None, f"data_snapshot_attestation schema must be {SNAPSHOT_ATTESTATION_SCHEMA!r}"
    snap = value.get("snapshot_sha256")
    if not _is_hex64(snap):
        return None, "data_snapshot_attestation snapshot_sha256 must be a 64-hex digest"
    method = value.get("method")
    if not isinstance(method, str) or not method.strip():
        return None, "data_snapshot_attestation method must be a non-empty string"
    norm_method = method.strip()
    if norm_method not in _TRUSTED_SNAPSHOT_METHODS:
        return None, (
            f"data_snapshot_attestation method {method!r} is not an allowlisted "
            "data-snapshot method"
        )
    model = value.get("model")
    if not isinstance(model, str) or not model.strip():
        return None, "data_snapshot_attestation model must be a non-empty string"
    desktop_pid = value.get("desktop_pid")
    if type(desktop_pid) is not int or desktop_pid <= 0:
        return None, "data_snapshot_attestation desktop_pid must be a positive integer"
    source_sha = value.get("source_sha256")
    if not _is_hex64(source_sha):
        return None, "data_snapshot_attestation source_sha256 must be a 64-hex digest"
    observed_utc = value.get("observed_utc")
    observed_dt = _parse_utc_timestamp(observed_utc)
    if observed_dt is None:
        return None, "data_snapshot_attestation observed_utc must be a valid UTC ISO-8601 timestamp"
    if check_freshness:
        now = reference_utc.astimezone(UTC) if reference_utc is not None else datetime.now(UTC)
        age = (now - observed_dt).total_seconds()
        if age < -max_future_skew_seconds:
            return None, "data_snapshot_attestation observed_utc is in the future"
        if age > max_age_seconds:
            return None, (
                f"data_snapshot_attestation observed_utc is stale ({int(age)}s > {max_age_seconds}s)"
            )
    if value.get("attested_by") != "modeling_port":
        return None, "data_snapshot_attestation attested_by must be 'modeling_port'"
    if expected_pid is not None and desktop_pid != expected_pid:
        return None, "data_snapshot_attestation desktop_pid contradicts target Desktop PID"
    if expected_source_sha256 is not None and source_sha != expected_source_sha256:
        return None, "data_snapshot_attestation source_sha256 contradicts report source"
    if expected_model is not None and model.strip() != expected_model.strip():
        return None, "data_snapshot_attestation model contradicts readiness scope model"
    return {
        "schema": SNAPSHOT_ATTESTATION_SCHEMA,
        "snapshot_sha256": str(snap),
        "method": norm_method,
        "model": model.strip(),
        "desktop_pid": desktop_pid,
        "source_sha256": str(source_sha),
        "observed_utc": str(observed_utc).strip(),
        "attested_by": "modeling_port",
    }, None


@dataclass(frozen=True)
class CoordinatorCaptureProof:
    """In-process trusted capture receipt issued solely by the VQS coordinator (T01).

    Plain dicts, JSON files, booleans, and public ``build_capture_receipt()``
    outputs carry unkeyed integrity hashes only and NEVER establish runtime
    freshness in ``verify_capture_receipt()`` or ``run_visual_qa()``.
    """

    _receipt_json: str
    _mac: bytes

    def as_dict(self) -> dict[str, Any]:
        """Return a fresh copy of the JSON-serializable receipt payload."""
        parsed = json.loads(self._receipt_json)
        return dict(parsed) if isinstance(parsed, dict) else {}

    @property
    def receipt_sha256(self) -> str:
        return str(self.as_dict().get("receipt_sha256") or "")


def _mac_receipt_json(receipt_json: str) -> bytes:
    return hmac.new(
        _PROCESS_RECEIPT_KEY,
        receipt_json.encode("utf-8"),
        hashlib.sha256,
    ).digest()


def _validate_receipt_inputs(
    *,
    run_id: str,
    stage: str,
    renders_dir: str | Path,
    bundle_dir: str | Path,
    source_sha256: str,
    bundle_sha256: str,
    desktop_pid: int | None,
    page_image_digests: Mapping[str, str],
    captured_utc: str | None,
    expected_manifest_sha256: str | None = None,
) -> dict[str, Any]:
    """Validate and assemble a run-bound capture receipt body without minting authority."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("capture receipt requires a non-empty run_id")
    if stage not in ("baseline_capture", "recapture"):
        raise ValueError(f"capture receipt stage must be baseline_capture or recapture, got {stage!r}")
    if not _is_hex64(source_sha256):
        raise ValueError("capture receipt requires a valid 64-hex source_sha256")
    if not _is_hex64(bundle_sha256):
        raise ValueError("capture receipt requires a valid 64-hex bundle_sha256")
    if type(desktop_pid) is not int or desktop_pid <= 0:
        raise ValueError("capture receipt requires a positive integer desktop_pid")
    if not isinstance(captured_utc, str) or not captured_utc.strip():
        raise ValueError("capture receipt requires an explicit captured_utc timestamp from the capture stage")
    if _parse_utc_timestamp(captured_utc) is None:
        raise ValueError("captured_utc must be a valid UTC ISO-8601 timestamp")
    if not isinstance(page_image_digests, Mapping) or not page_image_digests:
        raise ValueError("capture receipt requires non-empty page_image_digests")
    norm_pages: dict[str, str] = {}
    for k, v in sorted(page_image_digests.items()):
        if not isinstance(k, str) or not k.strip() or not _is_hex64(v):
            raise ValueError(f"capture receipt page digest invalid for {k!r}")
        norm_pages[k] = str(v)

    renders_root = Path(renders_dir)
    bundle_root = Path(bundle_dir)
    if (not renders_root.is_dir() or is_link_or_junction(renders_root)
            or not bundle_root.is_dir() or is_link_or_junction(bundle_root)):
        raise ValueError("capture receipt requires physical renders_dir and bundle_dir directories")
    try:
        same_dir = os.path.samefile(renders_root, bundle_root)
    except OSError:
        same_dir = renders_root.resolve() == bundle_root.resolve()
    if same_dir:
        raise ValueError("capture receipt renders_dir must be distinct from bundle_dir")

    manifest_path = renders_root / "capture-manifest.json"
    if not manifest_path.is_file() or is_link_or_junction(manifest_path):
        raise ValueError("capture receipt requires a physical capture-manifest.json")
    manifest_sha = file_digest(manifest_path)
    if expected_manifest_sha256 is not None and (
            not _is_hex64(expected_manifest_sha256) or manifest_sha != expected_manifest_sha256):
        raise ValueError("renders capture-manifest.json does not match capture-stage digest")
    bundle_manifest_path = bundle_root / "capture-manifest.json"
    if (not bundle_manifest_path.is_file()
            or is_link_or_junction(bundle_manifest_path)
            or file_digest(bundle_manifest_path) != manifest_sha):
        raise ValueError("bundle capture-manifest.json differs from freshly captured renders")

    body = {
        "schema": RUN_CAPTURE_RECEIPT_SCHEMA,
        "run_id": run_id.strip(),
        "stage": stage,
        "source_sha256": source_sha256,
        "capture_manifest_sha256": manifest_sha,
        "bundle_sha256": bundle_sha256,
        "captured_utc": captured_utc.strip(),
        "desktop_pid": desktop_pid,
        "page_image_digests": norm_pages,
    }
    return {**body, "receipt_sha256": _canonical_sha256(body)}


def build_capture_receipt(
    *,
    run_id: str,
    stage: str,
    renders_dir: str | Path,
    bundle_dir: str | Path,
    source_sha256: str,
    bundle_sha256: str,
    desktop_pid: int | None,
    page_image_digests: Mapping[str, str],
    captured_utc: str | None = None,
    expected_manifest_sha256: str | None = None,
) -> dict[str, Any]:
    """Assemble a plain serializable receipt record (untrusted integrity format only).

    This helper NEVER grants runtime freshness authority: ``verify_capture_receipt()``
    and ``run_visual_qa()`` refuse plain dicts and require an in-process
    ``CoordinatorCaptureProof`` issued by the coordinator after verifying a real
    passed capture stage.
    """
    return _validate_receipt_inputs(
        run_id=run_id,
        stage=stage,
        renders_dir=renders_dir,
        bundle_dir=bundle_dir,
        source_sha256=source_sha256,
        bundle_sha256=bundle_sha256,
        desktop_pid=desktop_pid,
        page_image_digests=page_image_digests,
        captured_utc=captured_utc,
        expected_manifest_sha256=expected_manifest_sha256,
    )


def _issue_coordinator_capture_proof(
    *,
    run_id: str,
    stage: str,
    renders_dir: str | Path,
    bundle_dir: str | Path,
    source_sha256: str,
    bundle_sha256: str,
    desktop_pid: int,
    page_image_digests: Mapping[str, str],
    captured_utc: str,
    expected_manifest_sha256: str,
) -> CoordinatorCaptureProof:
    """Issue a process-bound trusted capture proof (internal coordinator boundary only)."""
    receipt = _validate_receipt_inputs(
        run_id=run_id,
        stage=stage,
        renders_dir=renders_dir,
        bundle_dir=bundle_dir,
        source_sha256=source_sha256,
        bundle_sha256=bundle_sha256,
        desktop_pid=desktop_pid,
        page_image_digests=page_image_digests,
        captured_utc=captured_utc,
        expected_manifest_sha256=expected_manifest_sha256,
    )
    receipt_json = json.dumps(receipt, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return CoordinatorCaptureProof(
        _receipt_json=receipt_json,
        _mac=_mac_receipt_json(receipt_json),
    )


def verify_capture_receipt(
    receipt: Any,
    *,
    bundle_dir: str | Path,
    authority: Mapping[str, Any],
    expected_source_sha256: str,
    expected_run_id: str | None = None,
    expected_stage: str | None = None,
    expected_manifest_sha256: str | None = None,
    expected_desktop_pid: int | None = None,
    max_age_seconds: int = _DEFAULT_ATTESTATION_MAX_AGE_SECONDS,
    max_future_skew_seconds: int = _DEFAULT_MAX_FUTURE_SKEW_SECONDS,
    reference_utc: datetime | None = None,
) -> tuple[bool, list[str]]:
    """Verify a coordinator-issued capture proof against a verified bundle (T01).

    Refuses any caller-constructed dict, JSON payload, boolean, or public
    ``build_capture_receipt()`` output: only an authentic in-process
    ``CoordinatorCaptureProof`` bound to exact manifest bytes, PID, run/stage
    identity, and capture timestamp can establish runtime freshness.
    """
    if not isinstance(receipt, CoordinatorCaptureProof):
        return False, ["capture_receipt_untrusted_issuer"]
    if not isinstance(receipt._receipt_json, str) or not isinstance(receipt._mac, bytes):
        return False, ["capture_receipt_untrusted_issuer"]
    expected_mac = _mac_receipt_json(receipt._receipt_json)
    if not hmac.compare_digest(expected_mac, receipt._mac):
        return False, ["capture_receipt_untrusted_issuer"]
    doc = receipt.as_dict()
    if not isinstance(doc, Mapping) or not doc:
        return False, ["capture_receipt_not_an_object"]

    problems: list[str] = []
    if doc.get("schema") != RUN_CAPTURE_RECEIPT_SCHEMA:
        problems.append("capture_receipt_schema_mismatch")
    run_id = doc.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        problems.append("capture_receipt_missing_run_id")
    elif expected_run_id is not None and run_id != expected_run_id:
        problems.append("capture_receipt_run_id_mismatch")
    stage = doc.get("stage")
    if stage not in ("baseline_capture", "recapture"):
        problems.append("capture_receipt_invalid_stage")
    elif expected_stage is not None and stage != expected_stage:
        problems.append("capture_receipt_stage_mismatch")
    pid = doc.get("desktop_pid")
    if type(pid) is not int or pid <= 0:
        problems.append("capture_receipt_invalid_desktop_pid")
    elif expected_desktop_pid is not None and pid != expected_desktop_pid:
        problems.append("capture_receipt_desktop_pid_mismatch")
    if doc.get("source_sha256") != expected_source_sha256:
        problems.append("capture_receipt_source_sha256_mismatch")
    if doc.get("bundle_sha256") != authority.get("bundle_sha256"):
        problems.append("capture_receipt_bundle_sha256_mismatch")
    cap_manifest_sha = doc.get("capture_manifest_sha256")
    if not _is_hex64(cap_manifest_sha):
        problems.append("capture_receipt_manifest_sha256_invalid")
    else:
        if expected_manifest_sha256 is not None and cap_manifest_sha != expected_manifest_sha256:
            problems.append("capture_receipt_manifest_sha256_mismatch")
        bm_path = Path(bundle_dir) / "capture-manifest.json"
        try:
            actual_bm_sha = file_digest(bm_path)
        except (OSError, ValueError):
            actual_bm_sha = ""
        if actual_bm_sha != cap_manifest_sha:
            problems.append("capture_receipt_manifest_bytes_mismatch")
    observed_dt = _parse_utc_timestamp(doc.get("captured_utc"))
    if observed_dt is None:
        problems.append("capture_receipt_captured_utc_invalid")
    else:
        now = reference_utc.astimezone(UTC) if reference_utc is not None else datetime.now(UTC)
        age = (now - observed_dt).total_seconds()
        if age < -max_future_skew_seconds:
            problems.append("capture_receipt_captured_utc_in_future")
        elif age > max_age_seconds:
            problems.append("capture_receipt_stale")
    expected_digests = doc.get("page_image_digests")
    renders = authority.get("renders")
    if not isinstance(expected_digests, Mapping) or not isinstance(renders, Mapping) or not expected_digests:
        problems.append("capture_receipt_page_digests_missing")
    else:
        actual_digests = {
            pid_k: info.get("sha256")
            for pid_k, info in renders.items()
            if isinstance(info, Mapping)
        }
        if dict(expected_digests) != actual_digests:
            problems.append("capture_receipt_page_digests_mismatch")
    claimed_sha = doc.get("receipt_sha256")
    unhashed = {k: v for k, v in doc.items() if k != "receipt_sha256"}
    if not _is_hex64(claimed_sha) or _canonical_sha256(unhashed) != claimed_sha:
        problems.append("capture_receipt_seal_mismatch")
    return not problems, problems


def _resolve_attested_snapshot(
    data_snapshot_attestation: Mapping[str, Any] | None,
    data_snapshot_sha256: str | None,
    readiness: Mapping[str, Any] | None,
    *,
    expected_source_sha256: str,
    expected_model: str | None,
    trusted_live_modeling: bool = False,
) -> tuple[dict[str, Any] | None, str | None, bool, bool]:
    """Resolve independently attested data snapshot; never trust bare caller dicts or tokens."""
    if data_snapshot_sha256 is not None and not _is_hex64(data_snapshot_sha256):
        raise ValueError("data_snapshot_sha256 must be a 64-hex digest")

    from_readiness_raw = (
        readiness.get("data_snapshot_attestation")
        if isinstance(readiness, Mapping)
        else None
    )
    validated_readiness: dict[str, Any] | None = None
    if from_readiness_raw is not None:
        validated_readiness, err = validate_snapshot_attestation(
            from_readiness_raw,
            expected_source_sha256=expected_source_sha256,
            expected_model=expected_model,
        )
        if err is not None:
            raise ValueError(f"invalid readiness {err}")

    validated_arg: dict[str, Any] | None = None
    if data_snapshot_attestation is not None:
        validated_arg, err = validate_snapshot_attestation(
            data_snapshot_attestation,
            expected_source_sha256=expected_source_sha256,
            expected_model=expected_model,
        )
        if err is not None:
            raise ValueError(f"invalid {err}")

    if validated_arg is not None and validated_readiness is not None:
        if any(validated_arg[k] != validated_readiness[k] for k in _ATTESTATION_CORE_FIELDS):
            raise ValueError("conflicting data_snapshot_attestation between argument and readiness")
        attested = validated_arg
    else:
        attested = validated_arg or validated_readiness

    if attested is None:
        return None, None, data_snapshot_sha256 is not None, False

    resolved_sha = attested["snapshot_sha256"]
    if data_snapshot_sha256 is not None and data_snapshot_sha256 != resolved_sha:
        raise ValueError("conflicting data_snapshot_sha256 and data_snapshot_attestation")

    # S02: A caller-supplied attestation dictionary outside a live modeling-port
    # capture session never constitutes independent runtime proof.
    if not trusted_live_modeling:
        return None, None, data_snapshot_sha256 is not None, True
    return attested, resolved_sha, False, False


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
    data_snapshot_attestation: Mapping[str, Any] | None = None,
    data_snapshot_sha256: str | None = None,
    desktop_version: str | None = None,
    bridge_version: Sequence[int] | None = None,
    viewport: str | None = None,
    allow_unresolved_model: bool = False,
    _trusted_live_modeling: bool = False,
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

    report_path = Path(report)
    if not report_path.is_dir() or is_link_or_junction(report_path):
        raise ValueError("report directory missing or symlinked")
    info = report_context(report_path, allow_unresolved_model=allow_unresolved_model)
    expected_pages = [page["id"] for page in info["pages"]]
    if not expected_pages:
        raise ValueError("report declares no pages")

    expected_model: str | None = None
    if norm_readiness and isinstance(norm_readiness.get("scope_echo"), Mapping):
        raw_model = norm_readiness["scope_echo"].get("model")
        if isinstance(raw_model, str) and raw_model.strip():
            expected_model = raw_model.strip()

    (
        attested_snapshot,
        resolved_snapshot,
        unattested_caller_ignored,
        caller_attestation_untrusted,
    ) = _resolve_attested_snapshot(
        data_snapshot_attestation,
        data_snapshot_sha256,
        readiness,
        expected_source_sha256=info["source_sha256"],
        expected_model=expected_model,
        trusted_live_modeling=_trusted_live_modeling,
    )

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
        "data_snapshot_method": attested_snapshot["method"] if attested_snapshot else None,
        "data_snapshot_model": attested_snapshot["model"] if attested_snapshot else None,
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
        "runtime_context": runtime_context,
        "runtime_context_sha256": runtime_context_sha256,
        "global_fingerprint": global_fingerprint,
        "data_snapshot_sha256": resolved_snapshot,
        "data_snapshot_attested": attested_snapshot is not None,
        "data_snapshot_attestation": attested_snapshot,
        "unattested_caller_snapshot_ignored": unattested_caller_ignored,
        "caller_attestation_untrusted": caller_attestation_untrusted,
        "viewport": viewport,
        "page_order": expected_pages,
        "page_local_sha256": page_local,
        "pages": pages,
    }


def _validate_fingerprint_chain(
    page_fingerprints: Any,
    *,
    expected_pages: Sequence[str],
    manifest_source_sha256: str | None = None,
) -> tuple[list[str], Mapping[str, Any] | None, str | None, bool, str | None]:
    """Recompute and verify ``page_fingerprints`` hash chain and snapshot attestation."""
    problems: list[str] = []
    expected_set = set(expected_pages)
    if not isinstance(page_fingerprints, Mapping):
        return ["page_fingerprints malformed alongside page_provenance"], None, None, False, None
    if page_fingerprints.get("schema") != FINGERPRINT_SCHEMA:
        problems.append("page_fingerprints schema mismatch")
    global_fp = page_fingerprints.get("global_fingerprint")
    global_src = page_fingerprints.get("global_source_sha256")
    runtime_sha = page_fingerprints.get("runtime_context_sha256")
    fp_pages = page_fingerprints.get("pages")
    fp_local = page_fingerprints.get("page_local_sha256")
    if (not _is_hex64(global_fp)
            or not _is_hex64(global_src)
            or not _is_hex64(runtime_sha)
            or not isinstance(fp_pages, Mapping)):
        problems.append("page_fingerprints malformed alongside page_provenance")
        return problems, None, None, False, None

    if (manifest_source_sha256 is not None
            and page_fingerprints.get("source_sha256") != manifest_source_sha256):
        problems.append("page_fingerprints source_sha256 contradicts manifest source")

    # R08: recompute global_fingerprint from global_source_sha256 + runtime_context_sha256.
    recomputed_global = _canonical_sha256({
        "schema": FINGERPRINT_SCHEMA,
        "global_source_sha256": global_src,
        "runtime_context_sha256": runtime_sha,
    })
    if recomputed_global != global_fp:
        problems.append("page_fingerprints global_fingerprint hash chain mismatch")

    runtime_ctx = page_fingerprints.get("runtime_context")
    if runtime_ctx is not None:
        if not isinstance(runtime_ctx, Mapping):
            problems.append("page_fingerprints runtime_context malformed")
        else:
            if _canonical_sha256(runtime_ctx) != runtime_sha:
                problems.append("page_fingerprints runtime_context_sha256 hash chain mismatch")
            if runtime_ctx.get("data_snapshot_sha256") != page_fingerprints.get("data_snapshot_sha256"):
                problems.append("page_fingerprints runtime_context data_snapshot_sha256 mismatch")
            if runtime_ctx.get("viewport") != page_fingerprints.get("viewport"):
                problems.append("page_fingerprints runtime_context viewport mismatch")

    if set(fp_pages) != expected_set:
        problems.append("page_fingerprints pages differ from report pages")

    # R08: recompute every page_fingerprint from global_fingerprint + page_id + page_local_sha256.
    if not isinstance(fp_local, Mapping) or set(fp_local) != expected_set:
        problems.append("page_fingerprints page_local_sha256 missing or differs from report pages")
    else:
        for pid in expected_set:
            local_hex = fp_local.get(pid)
            if not _is_hex64(local_hex):
                problems.append(f"page_fingerprints page_local_sha256 invalid for {pid}")
                continue
            recomputed_page = _canonical_sha256({
                "global_fingerprint": global_fp,
                "page_id": pid,
                "page_local_sha256": local_hex,
            })
            if fp_pages.get(pid) != recomputed_page:
                problems.append(f"page_fingerprints page_fingerprint hash chain mismatch for {pid}")

    fp_snapshot: str | None = None
    fp_snapshot_attested = False
    raw_snap = page_fingerprints.get("data_snapshot_sha256")
    raw_attest = page_fingerprints.get("data_snapshot_attestation")
    if raw_snap is not None:
        if not _is_hex64(raw_snap):
            problems.append("page_fingerprints data_snapshot_sha256 malformed")
        else:
            fp_snapshot = str(raw_snap)
    if raw_attest is not None:
        validated_attest, att_err = validate_snapshot_attestation(
            raw_attest,
            expected_source_sha256=manifest_source_sha256 or page_fingerprints.get("source_sha256"),
            check_freshness=False,
        )
        if att_err is not None or validated_attest is None:
            problems.append(f"page_fingerprints {att_err or 'attestation invalid'}")
        elif fp_snapshot != validated_attest["snapshot_sha256"]:
            problems.append("page_fingerprints data_snapshot_sha256 contradicts data_snapshot_attestation")
        elif page_fingerprints.get("data_snapshot_attested") is not True:
            problems.append("page_fingerprints data_snapshot_attested flag must be true when attested")
        else:
            fp_snapshot_attested = True
    elif fp_snapshot is not None or page_fingerprints.get("data_snapshot_attested") is True:
        problems.append("page_fingerprints claims data_snapshot without modeling-port attestation")

    raw_vp = page_fingerprints.get("viewport")
    fp_viewport = raw_vp.strip() if isinstance(raw_vp, str) and raw_vp.strip() else None
    return problems, fp_pages, fp_snapshot, fp_snapshot_attested, fp_viewport


def _load_verified_baseline(
    baseline_bundle: str | Path,
    *,
    parent_bundle_dirs: Sequence[str | Path] | None = None,
    require_verified_lineage: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    """Verify baseline bundle cryptographically and enforce lineage authority (S04)."""
    from .review.bundle import verify as verify_bundle

    root = Path(baseline_bundle)
    if not root.is_dir() or is_link_or_junction(root):
        return None, "baseline_missing_or_symlinked"
    try:
        authority = verify_bundle(
            str(root),
            parent_bundle_dirs=(
                [str(p) for p in parent_bundle_dirs]
                if parent_bundle_dirs is not None else None
            ),
        )
    except (OSError, ValueError, TypeError):
        return None, "baseline_unverified"
    # S04: Integrity != lineage authority. Never trust a carried baseline whose
    # parent lineage was not verified back to a fresh capture root.
    if require_verified_lineage and authority.get("lineage_status") == "parent_bundle_unverified":
        return None, "baseline_lineage_unverified"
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
    chain_problems, pages_fp, fp_snapshot, fp_attested, fp_viewport = _validate_fingerprint_chain(
        fps,
        expected_pages=authority["pages"],
        manifest_source_sha256=authority["source_sha256"],
    )
    if chain_problems or pages_fp is None:
        return None, "baseline_fingerprints_invalid"
    global_fp = fps["global_fingerprint"]
    page_images = manifest.get("page_images")
    files = manifest.get("files")
    if not isinstance(page_images, dict) or not isinstance(files, dict):
        return None, "baseline_manifest_malformed"
    cal = manifest.get("calibration")
    baseline_viewport = fp_viewport
    if baseline_viewport is None and isinstance(cal, dict):
        cal_vp = cal.get("viewport")
        if isinstance(cal_vp, str) and cal_vp.strip():
            baseline_viewport = cal_vp.strip()
    return {
        "bundle_dir": str(root.resolve()),
        "bundle_sha256": authority["bundle_sha256"],
        "source_sha256": authority["source_sha256"],
        "lineage_status": authority.get("lineage_status"),
        "global_fingerprint": global_fp,
        "global_source_sha256": fps.get("global_source_sha256"),
        "runtime_context_sha256": fps.get("runtime_context_sha256"),
        "data_snapshot_sha256": fp_snapshot,
        "data_snapshot_attested": fp_attested,
        "data_snapshot_attestation": fps.get("data_snapshot_attestation"),
        "viewport": baseline_viewport,
        "pages": pages_fp,
        "page_images": page_images,
        "files": files,
        "calibration": cal,
    }, None


def _literal_textbox(doc):
    """Recognize only a closed, data-independent native text surface."""
    if not isinstance(doc, dict) or set(doc)-{"$schema","name","position","visual"}:
        return False
    position=doc.get("position")
    if (not isinstance(position,dict) or set(position)-{"x","y","width","height","z","tabOrder"}
            or any(type(position.get(k)) not in (int,float) for k in ("x","y","width","height"))):
        return False
    v=doc.get("visual")
    if not isinstance(v,dict) or v.get("visualType")!="textbox" or set(v)-{
            "visualType","objects","visualContainerObjects","drillFilterOtherVisuals"}:
        return False
    objects=v.get("objects",{})
    if not isinstance(objects,dict) or set(objects)!={"general"}:
        return False
    general=objects["general"]
    if not isinstance(general,list) or len(general)!=1 or not isinstance(general[0],dict) or set(general[0])!={"properties"}:
        return False
    props=general[0]["properties"]
    if not isinstance(props,dict) or set(props)!={"paragraphs"} or not isinstance(props["paragraphs"],list):
        return False
    for paragraph in props["paragraphs"]:
        if (not isinstance(paragraph,dict) or set(paragraph)-{"textRuns","horizontalTextAlignment"}
                or not isinstance(paragraph.get("textRuns"),list)):
            return False
        if "horizontalTextAlignment" in paragraph and not isinstance(paragraph["horizontalTextAlignment"],str):
            return False
        for run in paragraph["textRuns"]:
            if (not isinstance(run,dict) or set(run)-{"value","textStyle"}
                    or not isinstance(run.get("value"),str)):
                return False
            style=run.get("textStyle",{})
            if (not isinstance(style,dict) or set(style)-{"fontFamily","fontSize","color","fontWeight","fontStyle","textDecoration"}
                    or not all(isinstance(value,str) for value in style.values())):
                return False
    vco=v.get("visualContainerObjects",{})
    if not isinstance(vco,dict) or set(vco)-{"title","background","border","padding"}:
        return False

    def literal(slot):
        if not isinstance(slot,dict):
            return False
        if set(slot)=={"solid"}:
            solid=slot["solid"]
            if not isinstance(solid,dict) or set(solid)!={"color"}:
                return False
            slot=solid["color"]
            if not isinstance(slot,dict):
                return False
        if set(slot)!={"expr"} or not isinstance(slot["expr"],dict) or set(slot["expr"])!={"Literal"}:
            return False
        leaf=slot["expr"]["Literal"]
        return isinstance(leaf,dict) and set(leaf)=={"Value"} and isinstance(leaf["Value"],str)

    return all(isinstance(group,list) and len(group)==1 and isinstance(group[0],dict)
               and set(group[0])=={"properties"} and isinstance(group[0]["properties"],dict)
               and all(literal(slot) for slot in group[0]["properties"].values())
               for group in vco.values())


def _table_snapshot_reusable_pages(report: str | Path) -> set[str]:
    """Table content does not establish a data visual's runtime state.

    Only plain pages of closed literal text surfaces (or empty pages)
    qualify under row-content-only evidence. Unknown visuals, dynamic
    expressions, controls and saved interactions require fresh pixels.
    Stronger independent snapshot methods retain their existing contract.
    """
    from .pbir import read_report_files

    try:
        found = read_report_files(report)
        if found["issues"] or found["bookmarks"] or found["bookmark_groups"]:
            return set()
        if not isinstance(found["report"], dict):
            return set()
        if set(found["report"]) - {"$schema", "themeCollection", "layoutOptimization"}:
            return set()
        occupied = {page for (page,_),doc in found["visuals"].items() if not _literal_textbox(doc)}
        known = {f"definition/pages/{page}/visuals/{visual}/visual.json"
                 for page,visual in found["visuals"]}
        for rel in found["files"]:
            parts = Path(rel).parts
            if len(parts) >= 5 and parts[:2] == ("definition", "pages") and parts[3] == "visuals" and rel not in known:
                occupied.add(parts[2])
        return {page for page, doc in found["pages"].items()
                if page not in occupied and set(doc) <= {
                    "$schema", "name", "displayName", "width", "height", "displayOption"}}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return set()


def plan_capture(
    report: str | Path,
    *,
    baseline_bundle: str | Path | None = None,
    parent_bundle_dirs: Sequence[str | Path] | None = None,
    scale: int = 2,
    state: str = "default",
    interactions: Sequence[str] | None = None,
    readiness: Mapping[str, Any] | None = None,
    data_snapshot_attestation: Mapping[str, Any] | None = None,
    data_snapshot_sha256: str | None = None,
    desktop_version: str | None = None,
    bridge_version: Sequence[int] | None = None,
    viewport: str | None = None,
    allow_unresolved_model: bool = False,
    _trusted_live_modeling: bool = False,
) -> dict[str, Any]:
    """Classify every report page as ``capture_required`` or ``reusable_verified``.

    Fail-closed guarantee:
    - Never reuses a page unless BOTH current and baseline carry an independently
      attested ``data_snapshot_attestation`` emitted by a live modeling port
      (self-declared caller dicts, bare 64-hex tokens, invented methods, stale
      timestamps, and ``COUNTROWS`` probes NEVER qualify).
    - Never reuses a baseline bundle with unverified parent lineage (S04).
    - Never reuses when either baseline or current lacks a live measured
      runtime ``viewport`` (``None == None`` never authorizes reuse).
    - Never reuses across changed source, theme, model, viewport, scale,
      interaction state, Desktop/Bridge version, or tampered baseline bundles.
    """
    current = compute_page_fingerprints(
        report,
        scale=scale,
        state=state,
        interactions=interactions,
        readiness=readiness,
        data_snapshot_attestation=data_snapshot_attestation,
        data_snapshot_sha256=data_snapshot_sha256,
        desktop_version=desktop_version,
        bridge_version=bridge_version,
        viewport=viewport,
        allow_unresolved_model=allow_unresolved_model,
        _trusted_live_modeling=_trusted_live_modeling,
    )
    baseline: dict[str, Any] | None = None
    baseline_error: str | None = None
    if baseline_bundle is not None:
        baseline, baseline_error = _load_verified_baseline(
            baseline_bundle,
            parent_bundle_dirs=parent_bundle_dirs,
            require_verified_lineage=True,
        )

    decisions: dict[str, dict[str, Any]] = {}
    pages_to_capture: list[str] = []
    pages_reusable: list[str] = []

    current_snapshot = current["data_snapshot_sha256"]
    current_attested = bool(current["data_snapshot_attested"])
    baseline_snapshot = baseline.get("data_snapshot_sha256") if baseline else None
    baseline_attested = bool(baseline.get("data_snapshot_attested")) if baseline else False
    raw_cur_vp = current.get("viewport")
    current_viewport = raw_cur_vp.strip() if isinstance(raw_cur_vp, str) and raw_cur_vp.strip() else None
    raw_base_vp = baseline.get("viewport") if baseline else None
    baseline_viewport = raw_base_vp.strip() if isinstance(raw_base_vp, str) and raw_base_vp.strip() else None

    # Row snapshots attest table content only. Do not silently elevate
    # that method to visual-state equivalence, including old bundles made
    # by the first version of the local producer.
    row_only = any(isinstance(v, dict) and v.get("method") == "dax-model-table-checksums-v1"
                   for v in (current.get("data_snapshot_attestation"),
                             baseline.get("data_snapshot_attestation") if baseline else None))
    reusable_independent = _table_snapshot_reusable_pages(report) if row_only and baseline else set()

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
        if (not current_attested or not baseline_attested
                or not _is_hex64(current_snapshot) or not _is_hex64(baseline_snapshot)):
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "unattested_data_snapshot",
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
        # R09: Never allow None == None viewport reuse; both sides must prove viewport.
        if current_viewport is None or baseline_viewport is None:
            decisions[page_id] = {
                "action": "capture_required",
                "reason": "unproven_runtime_viewport",
                "page_fingerprint": fp,
            }
            pages_to_capture.append(page_id)
            continue
        if baseline_viewport != current_viewport:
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
        if row_only and page_id not in reusable_independent:
            decisions[page_id] = {"action": "capture_required",
                                  "reason": "visual_runtime_dependencies_unproven",
                                  "page_fingerprint": fp}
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
        "data_snapshot_proven": current_attested and _is_hex64(current_snapshot),
        "cross_revision_reuse_enabled": current_attested and current_viewport is not None,
        "unattested_caller_snapshot_ignored": bool(current["unattested_caller_snapshot_ignored"]),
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
    parent_bundle_dirs: Sequence[str | Path] | None = None,
) -> list[str]:
    """Validate manifest ``page_provenance`` + recomputed fingerprint chain fail-closed."""
    problems: list[str] = []
    if not isinstance(provenance, Mapping):
        return ["page_provenance is not an object"]
    expected_set = set(expected_pages)
    if set(provenance) != expected_set:
        problems.append("page_provenance keys differ from report pages")

    fp_pages: Mapping[str, Any] | None = None
    fp_snapshot: str | None = None
    fp_snapshot_attested = False
    fp_viewport: str | None = None
    if page_fingerprints is not None:
        chain_probs, fp_pages, fp_snapshot, fp_snapshot_attested, fp_viewport = _validate_fingerprint_chain(
            page_fingerprints,
            expected_pages=expected_pages,
            manifest_source_sha256=manifest_source_sha256,
        )
        problems.extend(chain_probs)

    verified_parents: dict[str, dict[str, Any]] = {}
    if parent_bundle_dirs is not None:
        # Index only integrity-verified bundles. Then follow the actual
        # parent digests, not every other directory as a recursive parent.
        # A supplied root must never be asked to verify its descendants.
        indexed = {}
        for directory in parent_bundle_dirs:
            loaded, err = _load_verified_baseline(
                directory, require_verified_lineage=False)
            if loaded is None:
                problems.append(f"parent bundle verification failed ({directory}): {err}")
                continue
            identity = loaded["bundle_sha256"]
            indexed[identity] = loaded
        active: set[str] = set()
        failed: set[str] = set()

        def resolve(identity):
            if identity in verified_parents:
                return True
            if identity in active or identity == bundle_sha256 or identity in failed:
                return False
            parent = indexed.get(identity)
            if parent is None:
                return False
            active.add(identity)
            try:
                root = Path(parent["bundle_dir"])
                raw = json.loads((root / "capture-manifest.json").read_text(encoding="utf-8-sig"))
                entries = raw.get("page_provenance", {})
                for page, item in entries.items():
                    if item.get("origin") != "carried_verified":
                        continue
                    upstream = item.get("carried_from_bundle_sha256")
                    if not resolve(upstream):
                        failed.add(identity)
                        return False
                    prior = verified_parents[upstream]
                    image = prior["page_images"].get(page)
                    if (prior["source_sha256"] != item.get("original_source_sha256")
                            or prior["pages"].get(page) != item.get("carried_from_page_fingerprint")
                            or prior["data_snapshot_sha256"] != item.get("data_snapshot_sha256")
                            or prior["files"].get(image) != item.get("sha256")):
                        failed.add(identity)
                        return False
                # Integrity must still match after reading dependency edges.
                check, _ = _load_verified_baseline(root, require_verified_lineage=False)
                if check is None or check["bundle_sha256"] != identity:
                    failed.add(identity)
                    return False
                verified_parents[identity] = parent
                return True
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                failed.add(identity)
                return False
            finally:
                active.discard(identity)

        for item in provenance.values():
            if isinstance(item, Mapping) and item.get("origin") == "carried_verified":
                identity = item.get("carried_from_bundle_sha256")
                if _is_hex64(identity) and not resolve(identity):
                    problems.append(f"parent bundle verification failed: {identity}")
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
            # R08: Both carried entry AND page_fingerprints MUST carry matching attested snapshot.
            if not _is_hex64(snap):
                problems.append(f"carried page_provenance missing verified data_snapshot_sha256: {page_id}")
            elif page_fingerprints is None:
                problems.append(f"carried page_provenance lacks page_fingerprints binding: {page_id}")
            elif not fp_snapshot_attested or not _is_hex64(fp_snapshot):
                problems.append(f"carried page_provenance lacks attested manifest data_snapshot_sha256: {page_id}")
            elif snap != fp_snapshot:
                problems.append(f"carried page_provenance data_snapshot_sha256 contradicts manifest: {page_id}")
            # R09: Carried page requires proven non-empty runtime viewport.
            if page_fingerprints is not None and fp_viewport is None:
                problems.append(f"carried page_provenance lacks proven runtime viewport: {page_id}")
            # R08: Verify parent bundle linkage whenever parent_bundle_dirs is provided.
            if parent_bundle_dirs is not None and _is_hex64(carried_bundle):
                parent = verified_parents.get(str(carried_bundle))
                if parent is None:
                    problems.append(f"carried page_provenance parent bundle not found: {page_id}")
                else:
                    if parent["source_sha256"] != entry.get("original_source_sha256"):
                        problems.append(f"carried page_provenance parent source mismatch: {page_id}")
                    if parent["pages"].get(page_id) != carried_fp:
                        problems.append(f"carried page_provenance parent fingerprint mismatch: {page_id}")
                    if parent.get("data_snapshot_sha256") != snap:
                        problems.append(f"carried page_provenance parent snapshot mismatch: {page_id}")
                    p_img = parent["page_images"].get(page_id)
                    p_sha = parent["files"].get(p_img) if isinstance(p_img, str) else None
                    if p_sha != entry.get("sha256"):
                        problems.append(f"carried page_provenance parent render digest mismatch: {page_id}")
    return problems
