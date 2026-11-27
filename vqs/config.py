"""Project configuration (vqs.json): profiles, states, oracles, permissions.

``load_config`` reads an explicit path, a ``vqs.json`` in the current
directory, or falls back to defaults when no file exists — a missing
file is never an error. Present-but-malformed files yield issues and
the safe defaults, never a crash and never silently-ignored content:
callers surface the issues as blocked reasons.

Schema ``vqs.config/1`` keys (unknown top-level keys are rejected):

- ``design_profile``: otherwise-opaque dict recorded into review
  provenance. Its optional ``policies`` object has the two validated,
  opt-in style-policy booleans documented by :func:`effective_policy`.
- ``supported_states``: saved-state names a review may target
  (default ``["default"]``).
- ``questions``/``oracles``: lists appended to review facts; base
  pipeline oracles validate their own entries.
- ``recipes``: opaque dict of repair recipe allowlists, recorded only
  (consumed by the repair engine).
- ``data_permissions``: ``allow_cloud``/``allow_desktop`` booleans
  (default False); review scopes requiring them block otherwise.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "vqs.config/1"

_KNOWN_KEYS = frozenset({
    "schema_version", "design_profile", "supported_states", "questions",
    "oracles", "recipes", "data_permissions",
})

_POLICY_KEYS = frozenset({
    "peer_typography_consistency", "kpi_row_height_15_percent",
})


def style_policy_issues(config: dict[str, Any]) -> list[str]:
    """Validate the reserved style policy namespace for all entry points."""
    profile = config.get("design_profile", {})
    if not isinstance(profile, dict) or "policies" not in profile:
        return []
    policies = profile["policies"]
    if not isinstance(policies, dict):
        return ["design_profile.policies must be an object"]
    issues = []
    for key in sorted(policies, key=str):
        if key not in _POLICY_KEYS:
            issues.append(f"unknown design_profile.policies key: {key}")
        elif type(policies[key]) is not bool:
            issues.append(f"design_profile.policies.{key} must be a boolean")
    return issues


def effective_policy(config: dict[str, Any] | None = None) -> dict[str, bool]:
    """Return the complete, canonical style policy (all defaults explicit)."""
    profile = config.get("design_profile", {}) if isinstance(config, dict) else {}
    policies = profile.get("policies", {}) if isinstance(profile, dict) else {}
    if not isinstance(policies, dict):
        policies = {}
    return {key: policies.get(key, False) is True for key in sorted(_POLICY_KEYS)}


def policy_sha256(config: dict[str, Any] | None = None) -> str:
    """Stable identity of the effective policy, independent of opaque config."""
    raw = json.dumps(effective_policy(config), sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def default_config() -> dict[str, Any]:
    """Safe defaults used when no vqs.json exists."""
    return {"schema_version": SCHEMA_VERSION,
            "design_profile": {},
            "supported_states": ["default"],
            "questions": [],
            "oracles": [],
            "recipes": {},
            "data_permissions": {"allow_cloud": False,
                                 "allow_desktop": False}}


def _issues_for(data: Any) -> list[str]:
    if not isinstance(data, dict):
        return ["config document is not an object"]
    issues = []
    for key in sorted(data):
        if key not in _KNOWN_KEYS:
            issues.append(f"unknown config key: {key}")
    version = data.get("schema_version", SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        issues.append(f"unsupported schema_version: {version!r}")
    for key in ("design_profile", "recipes"):
        if key in data and not isinstance(data[key], dict):
            issues.append(f"{key} must be an object")
    issues.extend(style_policy_issues(data))
    states = data.get("supported_states", ["default"])
    if (not isinstance(states, list) or not states
            or not all(isinstance(s, str) and s for s in states)):
        issues.append("supported_states must be a non-empty string list")
    for key in ("questions", "oracles"):
        if key in data and not isinstance(data[key], list):
            issues.append(f"{key} must be a list")
    permissions = data.get("data_permissions", {})
    if not isinstance(permissions, dict):
        issues.append("data_permissions must be an object")
    else:
        for key in ("allow_cloud", "allow_desktop"):
            if key in permissions and not isinstance(permissions[key], bool):
                issues.append(f"data_permissions.{key} must be a boolean")
    return issues


def load_config(path: str | Path | None = None) -> tuple[dict[str, Any],
                                                         list[str]]:
    """Load vqs.json; (config, issues). Missing file -> defaults, no issues."""
    candidate = Path(path) if path is not None else Path.cwd() / "vqs.json"
    if path is None and not candidate.is_file():
        return default_config(), []
    try:
        data = json.loads(candidate.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        return default_config(), [f"unreadable config: {exc}"]
    except ValueError as exc:
        return default_config(), [f"invalid config JSON: {exc}"]
    issues = _issues_for(data)
    if issues:
        return default_config(), issues
    merged = default_config()
    merged.update({k: v for k, v in data.items() if k in _KNOWN_KEYS})
    permissions = dict(merged["data_permissions"])
    permissions.update(data.get("data_permissions", {}))
    merged["data_permissions"] = permissions
    return merged, []
