"""Structured reviewer provider boundary (P0-U6 items 24-26).

``request-review``/form/bundle stay as debugging/portable escape hatches.
The primary UX is a ReviewPort: it consumes an exact source-bound
bundle (verified renders, never bare pixels) and returns typed
observations. The coordinator calls the port when configured and seals
the reviewer evidence; fixer/reviewer separation is enforced on the
normalized identity (case/padding aliases of the fixer refuse), and
the port's own reviewer_id must match the claimed id, so a fixer
port cannot review under another identity. A missing reviewer
capability blocks visual acceptance; a port failure or malformed
observation blocks the handoff loudly. Tests use explicit fakes with
synthetic labels — never a faked vision result.
"""
from __future__ import annotations

import importlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..contracts.types import normalize_identity

REVIEWER_VERSION = "vqs.reviewer/1"
OBSERVATION_VERDICTS = ("pass", "fail", "blocked", "not_applicable")


class ReviewError(OSError):
    """Reviewer refusal; the message names the exact contract breach."""


class ReviewPort:
    """Reviewer capability contract (duck-typed).

    ``reviewer_id`` is a non-empty reviewer identity string.
    ``review(bundle_dir)`` consumes a verified vqs review bundle
    directory and returns ``{"observations": [...]}`` where each
    observation is ``{"page_id": str, "check": str,
    "verdict": "pass" | "fail" | "blocked" | "not_applicable"}`` with optional
    JSON-native detail. Anything else raises ReviewError upstream —
    the port never returns free-form vision prose.
    """

    reviewer_id: str = ""

    def review(self, bundle_dir: str) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError


def _dotted(path: str) -> Any:
    """Import ``module:attr`` or ``module.attr``; ReviewError on failure."""
    target = path.strip()
    module_name, _, attr = (target.rpartition(":") if ":" in target
                            else target.rpartition("."))
    if not module_name or not attr:
        raise ReviewError(f"reviewer must be an object or dotted path, "
                          f"got {path!r}")
    try:
        module = importlib.import_module(module_name)
    except (ImportError, ValueError) as exc:
        raise ReviewError(
            f"reviewer import failed for {path!r}: {exc}") from exc
    try:
        return getattr(module, attr)
    except AttributeError as exc:
        raise ReviewError(
            f"reviewer {path!r} has no attribute {attr!r}") from exc


def resolve_reviewer(spec: Any) -> tuple[Any | None, str | None]:
    """Resolve a reviewer spec to (port, reviewer_id); None stays None.

    Objects are duck-checked (callable ``review`` + non-empty
    ``reviewer_id``); built-in shorthands ``muse``, ``muse:legacy``, and
    ``muse:page_composition`` instantiate ``MuseVisionReviewer``; other
    strings resolve as dotted paths. Anything else raises ReviewError
    instead of degrading into manual review.
    """
    if spec is None:
        return None, None
    if isinstance(spec, str):
        norm = spec.strip()
        if norm in ("muse", "muse:legacy", "muse:page_composition"):
            from .muse import MuseVisionReviewer

            mode = "page_composition" if norm == "muse:page_composition" else "legacy"
            port: Any = MuseVisionReviewer(mode=mode)
        else:
            port = _dotted(spec)
    else:
        port = spec
    reviewer_id = getattr(port, "reviewer_id", None)
    review = getattr(port, "review", None)
    if (not isinstance(reviewer_id, str) or not reviewer_id.strip()
            or not callable(review)):
        raise ReviewError("reviewer must expose a non-empty reviewer_id "
                          "and a callable review(bundle_dir)")
    return port, reviewer_id.strip()


def resolve_specialist_provider(spec: Any) -> Any | None:
    """Resolve a specialist provider spec to an object with callable ``review_task``.

    Supports ``None``, duck-typed provider objects, built-in shorthand
    ``muse:high:<model>`` (instantiating ``MuseHighSpecialist``), or dotted
    ``module:attr`` paths. Raises ``ReviewError`` on any invalid spec.
    """
    if spec is None:
        return None
    if isinstance(spec, str):
        norm = spec.strip()
        if norm.startswith("muse:high:"):
            model = norm[len("muse:high:"):].strip()
            if not model:
                raise ReviewError("muse:high:<model> requires a non-empty model name")
            from .providers.muse import MuseHighSpecialist

            provider: Any = MuseHighSpecialist(model=model)
        else:
            provider = _dotted(norm)
    else:
        provider = spec
    if not callable(getattr(provider, "review_task", None)):
        raise ReviewError("specialist provider must expose a callable review_task(task, page, crop)")
    return provider


_MATRIX_VISUAL_TYPES = frozenset({"table", "tableex", "matrix", "pivottable"})


def verify_neutral_observations(
    observations: list[dict[str, Any]],
    bundle_dir: str | Path,
) -> list[dict[str, Any]]:
    """Verify ``not_applicable`` observations against sealed PBIR inventory.

    A neutral result is valid ONLY for ``table_matrix_overflow`` on a page whose
    source-bound ``inventory.json`` contains no table, matrix, or pivotTable.
    Rejects ``not_applicable`` on matrix-bearing pages or any other check.
    """
    neutral = [item for item in observations if item.get("verdict") == "not_applicable"]
    if not neutral:
        return []
    try:
        inventory = json.loads(
            (Path(bundle_dir) / "inventory.json").read_text(encoding="utf-8")
        )
        indexed = {page["id"]: page for page in inventory["pages"]}
        for item in neutral:
            visuals = indexed[item["page_id"]]["visuals"]
            if (item["check"] != "table_matrix_overflow"
                    or not isinstance(visuals, list)
                    or any(str(visual["visual_type"]).casefold()
                           in _MATRIX_VISUAL_TYPES
                           for visual in visuals)):
                raise ValueError("neutral result conflicts with PBIR")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError(
            "not_applicable requires a verified matrix-free page"
        ) from exc
    return neutral


def _check_observations(
    payload: Any,
    pages: list[str],
    *,
    required_checks: Sequence[str] | None = None,
    bundle_dir: str | Path | None = None,
) -> list[dict]:
    """Validate typed observations and full page/check coverage; ReviewError on breach."""
    if not isinstance(payload, dict):
        raise ReviewError("reviewer must return an observations object")
    observations = payload.get("observations")
    if not isinstance(observations, list):
        raise ReviewError("reviewer observations must be a list")
    if not observations:
        raise ReviewError("reviewer returned zero observations; visual review incomplete")
    seen: set[tuple[str, str]] = set()
    clean: list[dict] = []
    for position, item in enumerate(observations):
        where = f"observation {position}"
        if not isinstance(item, dict):
            raise ReviewError(f"{where} is not an object")
        page_id, check, verdict = (item.get("page_id"), item.get("check"),
                                   item.get("verdict"))
        if not isinstance(page_id, str) or page_id not in pages:
            raise ReviewError(f"{where} names an unknown page: "
                              f"{page_id!r}")
        if not isinstance(check, str) or not check.strip():
            raise ReviewError(f"{where} needs a non-empty check name")
        if verdict not in OBSERVATION_VERDICTS:
            raise ReviewError(f"{where} has an untyped verdict: "
                              f"{verdict!r}")
        key = (page_id, check)
        if key in seen:
            raise ReviewError(f"duplicate observation for {page_id}/{check}")
        seen.add(key)
        clean.append({"page_id": page_id, "check": check,
                      "verdict": verdict,
                      "detail": item.get("detail")})
    unreviewed_pages = set(pages) - {item["page_id"] for item in clean}
    if unreviewed_pages:
        raise ReviewError("reviewer omitted required page observations: "
                          + ", ".join(sorted(unreviewed_pages)))
    verified_na_by_page: dict[str, set[str]] = {pid: set() for pid in pages}
    if any(item["verdict"] == "not_applicable" for item in clean):
        if bundle_dir is not None:
            for item in verify_neutral_observations(clean, bundle_dir):
                verified_na_by_page[item["page_id"]].add(item["check"])
        elif required_checks:
            raise ReviewError("not_applicable requires a verified matrix-free page")
    if required_checks:
        req = tuple(c.strip() for c in required_checks if isinstance(c, str) and c.strip())
        if req:
            covered_by_page: dict[str, set[str]] = {
                pid: set(verified_na_by_page[pid]) for pid in pages
            }
            for item in clean:
                if item["verdict"] in ("pass", "fail", "blocked"):
                    covered_by_page[item["page_id"]].add(item["check"])
            for pid in pages:
                missing = [chk for chk in req if chk not in covered_by_page[pid]]
                if missing:
                    raise ReviewError(
                        f"reviewer omitted required check(s) on {pid}: "
                        + ", ".join(missing)
                    )
    try:
        json.dumps(clean, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ReviewError(
            f"reviewer observations are not JSON-sealable: {exc}") from exc
    return clean


validate_observations = _check_observations


def review_bundle(*, bundle_dir: str, reviewer: Any, reviewer_id: str,
                  fixer_id: str) -> dict[str, Any]:
    """Run the reviewer over a verified bundle; return the sealed record.

    The bundle is re-verified first (tampered renders never reach the
    reviewer); the reviewer/fixer separation is enforced; observations
    are validated and bound to the verified render hashes. Raises
    ReviewError with a precise reason on any breach.
    """
    from .bundle import verify as verify_bundle

    if not isinstance(fixer_id, str) or not fixer_id.strip():
        raise ReviewError("review needs a non-empty fixer id")
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        raise ReviewError("review needs a non-empty reviewer id")
    if normalize_identity(reviewer_id) == normalize_identity(fixer_id):
        raise ReviewError("fixer/reviewer separation violated: reviewer "
                          f"{reviewer_id!r} is the fixer")
    actual_id = getattr(reviewer, "reviewer_id", None)
    if (not isinstance(actual_id, str) or not actual_id.strip()
            or normalize_identity(actual_id)
            != normalize_identity(reviewer_id)):
        raise ReviewError("reviewer identity mismatch: the port reports "
                          f"{actual_id!r}, not the claimed {reviewer_id!r}; "
                          "a fixer port cannot review under another id")
    try:
        authority = verify_bundle(bundle_dir)
    except (ValueError, OSError, TypeError) as exc:
        raise ReviewError(f"review bundle invalid: {exc}") from exc
    pages = authority.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ReviewError("verified bundle carries no pages")
    try:
        payload = reviewer.review(bundle_dir)
    except ReviewError:
        raise
    except Exception as exc:
        raise ReviewError(f"reviewer failed: {type(exc).__name__}: "
                          f"{exc}") from exc
    observations = _check_observations(payload, [
        page for page in pages if isinstance(page, str)])
    # A neutral result is valid only for a matrix check on a page whose
    # source-bound inventory contains no table/matrix. Do not trust a model
    # or external reviewer to declare its own N/A without source proof.
    neutral = verify_neutral_observations(observations, bundle_dir)
    # Preserve the existing three-key tally for consumers with no N/A.
    tally = {verdict: sum(1 for item in observations
                          if item["verdict"] == verdict)
             for verdict in ("pass", "fail", "blocked")}
    if neutral:
        tally["not_applicable"] = len(neutral)
    # N/A does not inflate PASS, and an N/A-only page cannot pass review.
    visual = ("blocked" if tally["blocked"] or not (tally["pass"] or tally["fail"])
              else "fail" if tally["fail"] else "pass")
    verified = authority.get("renders")
    verified = verified if isinstance(verified, dict) else {}
    renders = {binding.get("image"): binding.get("sha256")
               for binding in verified.values()
               if isinstance(binding, dict)}
    geometry = (authority.get("calibration")
                if isinstance(authority.get("calibration"), dict)
                else {})
    review_images = authority.get("review_images", authority["renders"])
    return {"reviewer": reviewer_id, "fixer": fixer_id,
            "review_images": review_images,
            "review_image_basis": authority.get(
                "review_image_basis", "raw_desktop_window"),
            "geometry_calibration": geometry.get("geometry_calibration",
                                                "unknown"),
            "source_sha256": authority.get("source_sha256"),
            "bundle_sha256": authority.get("bundle_sha256"),
            "renders": renders, "pages": pages,
            "observations": observations, "tally": tally,
            "visual": visual, "version": REVIEWER_VERSION}