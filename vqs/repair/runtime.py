"""Disposable-candidate runtime verification (P0-U4 live-fire glue).

The manual operator runbook — open the candidate in Desktop, reload,
screenshot, compare — moves into VQS with one hard boundary: VQS only
ever opens and binds the DISPOSABLE candidate. The original path is
never opened, reloaded, or captured here; a Desktop instance holding
the original refuses with a precise reason instead of being driven.

A bridge port abstracts the live Desktop. ``LocalBridgePort`` shells
to the real ``powerbi-desktop`` binary (1.0.0 contract: ``open
<report>`` opens a PBIP/PBIX then waits for bridge status;
``reload --pid`` reloads in place); anything it cannot do (binary
absent, open/reload rejected) raises with the exact Bridge output and
the caller seals ``blocked`` — never a faked pass. Tests inject fake
ports; production capture runs through the U3-hardened
``capture.capture`` (lease, readiness, measured calibration).

Candidate lifecycle: VQS opens the disposable candidate itself via
the port (``open_candidate_instance``), binds the newly observed
instance by exact candidate path (never by assumption), then reloads
and captures that exact PID. An owner-provided ``--pid`` stays
supported as a user-owned instance under the strict save-state
policy; it never grants VQS the right to open or reload anything
else.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any


class BridgeUnavailable(OSError):
    """No live Desktop capability; the exact missing piece is the message."""


class BridgePort:
    """Live Desktop operations a runtime check may use (duck-typed).

    ``status`` returns the raw Bridge status payload (a dict with an
    ``instances`` list). ``reload`` reloads the PID in place and raises
    OSError carrying the Bridge output when the Bridge refuses.
    """

    def status(self) -> dict[str, Any]:  # pragma: no cover - port contract
        raise NotImplementedError

    def open(self, report: str, timeout: int = 60) -> None:  # pragma: no cover
        """Open a PBIP/PBIX file, waiting for bridge status (1.0.0 ``open``)."""
        raise NotImplementedError

    def reload(self, pid: int) -> None:  # pragma: no cover - port contract
        raise NotImplementedError


class LocalBridgePort(BridgePort):
    """Subprocess-backed port over the real ``powerbi-desktop`` binary."""

    def __init__(self, binary: str | None = None, timeout: int = 60) -> None:
        resolved = binary or shutil.which("powerbi-desktop")
        if resolved is None:
            raise BridgeUnavailable("powerbi-desktop not on PATH")
        self.binary = resolved
        self.timeout = timeout

    def _run(self, args: list[str]) -> tuple[int, str]:
        try:
            completed = subprocess.run(
                [self.binary, *args], capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise BridgeUnavailable(
                f"Bridge timed out: {' '.join(args)}") from exc
        except OSError as exc:
            raise BridgeUnavailable(
                f"Bridge unreachable: {exc}") from exc
        return completed.returncode, (
            completed.stdout + completed.stderr).strip()

    def status(self) -> dict[str, Any]:
        code, output = self._run(["status"])
        if code != 0:
            raise BridgeUnavailable(f"Bridge status failed: {output[:300]}")
        try:
            payload = json.loads(output)
        except ValueError as exc:
            raise BridgeUnavailable(
                f"Bridge status is not JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise BridgeUnavailable("Bridge status is not a JSON object")
        return payload

    def open(self, report: str, timeout: int = 60) -> None:
        code, output = self._run(["open", report, "--timeout", str(timeout)])
        if code != 0:
            raise BridgeUnavailable(
                f"Bridge open rejected for {report}: {output[:300]}")

    def reload(self, pid: int) -> dict[str, Any]:
        code, output = self._run(["reload", "--pid", str(pid)])
        if code != 0:
            raise BridgeUnavailable(
                f"Bridge reload rejected for PID {pid}: {output[:300]}")
        # Bridge 1.0.0 prints {"status":"ok","pid":N,"result":{"success":true}}.
        try:
            payload = json.loads(output)
        except ValueError as exc:
            raise BridgeUnavailable(f"Bridge reload output is not JSON: {exc}") from exc
        if (not isinstance(payload, dict) or payload.get("status") != "ok"
                or str(payload.get("pid")) != str(pid)
                or not isinstance(payload.get("result"), dict)
                or payload["result"].get("success") is not True):
            raise BridgeUnavailable(f"Bridge reload result unproven for PID {pid}: {output[:300]}")
        return payload


def _same_path(left: str, right: str) -> bool:
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(
        os.path.abspath(right))






















