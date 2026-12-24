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

import os
import stat
from pathlib import Path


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










































