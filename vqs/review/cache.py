"""Exact-key review-call deduplication cache for vision specialists and page sweeps.

A cached review observation may be reused ONLY when every binding input matches
identically: verified page image SHA-256, optional crop SHA-256, specialist code,
prompt version, exact prompt content SHA-256, task context (source/page/visual),
actual attested model identity, and reasoning effort.

A fallback model's answer MUST NEVER be stored under or returned for a different
requested model identity.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..capture_plan import is_link_or_junction

SCHEMA = "vqs.review-cache/2"
_HEX64 = frozenset("0123456789abcdef")


def _is_hex64(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in _HEX64 for c in value)


def specialist_prompt_sha256(prompt: str, checks: Sequence[str]) -> str:
    """Deterministic SHA-256 of exact specialist prompt text and check tuple."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("specialist prompt must be a non-empty string")
    return hashlib.sha256(
        json.dumps(
            {"prompt": prompt, "checks": list(checks)},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8"),
    ).hexdigest()


def review_cache_key(
    *,
    image_sha256: str,
    crop_sha256: str | None,
    specialist: str,
    prompt_version: str,
    model_id: str,
    effort: str,
    prompt_sha256: str | None = None,
    source_sha256: str | None = None,
    page_id: str | None = None,
    visual_id: str | None = None,
    visual_type: str | None = None,
) -> str:
    """Compute strict deterministic deduplication key for one review invocation."""
    if not _is_hex64(image_sha256):
        raise ValueError("image_sha256 must be a 64-hex digest")
    for label, digest_val in (
        ("crop_sha256", crop_sha256),
        ("prompt_sha256", prompt_sha256),
        ("source_sha256", source_sha256),
    ):
        if digest_val is not None and not _is_hex64(digest_val):
            raise ValueError(f"{label} must be a 64-hex digest or None")
    for label, value in (
        ("specialist", specialist),
        ("prompt_version", prompt_version),
        ("model_id", model_id),
        ("effort", effort),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be a non-empty string")
    for label, opt_str in (("page_id", page_id), ("visual_id", visual_id), ("visual_type", visual_type)):
        if opt_str is not None and (not isinstance(opt_str, str) or not opt_str.strip()):
            raise ValueError(f"{label} must be a non-empty string or None")
    payload = {
        "schema": SCHEMA,
        "image_sha256": image_sha256,
        "crop_sha256": crop_sha256,
        "specialist": specialist.strip(),
        "prompt_version": prompt_version.strip(),
        "prompt_sha256": prompt_sha256,
        "source_sha256": source_sha256,
        "page_id": page_id.strip() if page_id is not None else None,
        "visual_id": visual_id.strip() if visual_id is not None else None,
        "visual_type": visual_type.strip() if visual_type is not None else None,
        "model_id": model_id.strip(),
        "effort": effort.strip(),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
    ).hexdigest()


class ReviewDeduplicationCache:
    """Fail-closed in-memory or JSON-file cache for verified specialist/page reviews."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = Path(path) if path is not None else None
        self._entries: dict[str, dict[str, Any]] = {}
        self.hits = 0
        self.misses = 0
        if self._path is not None and self._path.exists():
            self._load()

    def _load(self) -> None:
        assert self._path is not None
        if is_link_or_junction(self._path) or not self._path.is_file():
            raise ValueError("review cache path is symlinked or not a regular file")
        raw = json.loads(self._path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
            raise ValueError("review cache schema invalid")
        entries = raw.get("entries")
        if not isinstance(entries, dict):
            raise TypeError("review cache entries must be an object")
        for key, record in entries.items():
            if not _is_hex64(key) or not isinstance(record, dict):
                raise ValueError("review cache entry malformed")
            if (record.get("key") != key
                    or not _is_hex64(record.get("payload_sha256"))
                    or not isinstance(record.get("payload"), dict)):
                raise ValueError("review cache entry digest or payload malformed")
            expected_payload_sha = hashlib.sha256(
                json.dumps(
                    record["payload"], sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                ).encode("utf-8"),
            ).hexdigest()
            if expected_payload_sha != record["payload_sha256"]:
                raise ValueError("review cache entry payload digest mismatch")
            self._entries[key] = record

    def get(self, key: str, *, expected_model: str | None = None,
            accept_payload: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any] | None:
        if not _is_hex64(key):
            raise ValueError("invalid review cache key")
        record = self._entries.get(key)
        if record is None:
            self.misses += 1
            return None
        if expected_model is not None:
            receipt = record["payload"].get("receipt") if isinstance(record["payload"], dict) else None
            actual_model = receipt.get("actual_model") if isinstance(receipt, dict) else None
            if actual_model != expected_model:
                self.misses += 1
                return None
        payload = json.loads(json.dumps(record["payload"]))
        if accept_payload is not None and not accept_payload(payload):
            self.misses += 1
            return None
        self.hits += 1
        return {
            "payload": payload,
            "cached_from_payload_sha256": record["payload_sha256"],
            "cache_key": key,
        }

    def put(self, key: str, payload: Mapping[str, Any]) -> str:
        if not _is_hex64(key):
            raise ValueError("invalid review cache key")
        if not isinstance(payload, Mapping):
            raise TypeError("review cache payload must be a mapping")
        serialized = json.dumps(
            dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        payload_sha = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        self._entries[key] = {
            "key": key,
            "payload_sha256": payload_sha,
            "payload": json.loads(serialized),
        }
        if self._path is not None:
            if self._path.exists() and is_link_or_junction(self._path):
                raise ValueError("refusing to write symlinked review cache")
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps({"schema": SCHEMA, "entries": self._entries}, indent=2, sort_keys=True),
                encoding="utf-8",
            )
        return payload_sha

    def stats(self) -> dict[str, int]:
        return {"entries": len(self._entries), "hits": self.hits, "misses": self.misses}
