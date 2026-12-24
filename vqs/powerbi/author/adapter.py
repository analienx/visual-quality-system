"""Backend selection + Microsoft validation adjudication (R6-E07).

Policies: ``auto`` (Microsoft when probed available, else the direct
writer — the selection is recorded, so never silent), ``microsoft``
(explicit; any tool/validation failure blocks or fails, never falls
back), ``direct`` (explicit recorded fallback to the typed isolated
candidate-file writer). ``run_backend`` never raises: runner crashes
are recorded as blocked evidence.
"""
from __future__ import annotations

from typing import Any

POLICIES = ("auto", "microsoft", "direct")




def select(policy: str, probe_result: dict[str, Any]) -> dict[str, str]:
    """Choose the backend for a validated policy; fail fast otherwise."""
    if policy not in POLICIES:
        raise ValueError(f"unknown authoring policy: {policy!r}")
    if policy == "direct":
        return {"backend": "direct", "policy": policy,
                "reason": "explicit direct fallback selected"}
    if policy == "microsoft":
        return {"backend": "microsoft", "policy": policy,
                "reason": "explicit Microsoft validation selected"}
    if probe_result.get("available") is True:
        return {"backend": "microsoft", "policy": policy,
                "reason": "tool probed available"}
    return {"backend": "direct", "policy": policy,
            "reason": "tool unavailable; explicit recorded fallback"}






