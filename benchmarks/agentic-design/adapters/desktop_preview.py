"""Independent Microsoft Authoring CLI validation and capture adapters.

Uses official Microsoft CLIs directly so evaluation never depends on VQS's
own scoring or capture helpers.
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from common import sanitize_text, sha256_bytes

from . import CaptureAdapter

# Minimal valid 1x1 RGB PNG for deterministic offline mock capture tests.
_MOCK_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)


def validate_with_authoring_cli(report_dir: Path, *, timeout: int = 120) -> dict[str, Any]:
    """Run official `@microsoft/powerbi-report-authoring-cli` structural validation."""
    exe = shutil.which("powerbi-report-author")
    if not exe:
        return {
            "status": "NOT_RUN",
            "reason": "powerbi-report-author CLI not installed on PATH",
            "errors": None,
            "warnings": None,
        }
    try:
        proc = subprocess.run(
            [exe, "validate", str(report_dir), "--format", "json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "status": "NOT_RUN",
            "reason": f"authoring CLI invocation failed: {sanitize_text(str(exc))}",
            "errors": None,
            "warnings": None,
        }

    raw_out = (proc.stdout or "").strip()
    parsed: dict[str, Any] | None = None
    if raw_out:
        try:
            candidate = json.loads(raw_out)
            if isinstance(candidate, dict):
                parsed = candidate
        except json.JSONDecodeError:
            parsed = None

    if proc.returncode == 0:
        err_count = 0
        warn_count = 0
        if isinstance(parsed, dict):
            errors = parsed.get("errors")
            warnings = parsed.get("warnings")
            if isinstance(errors, list):
                err_count = len(errors)
            elif isinstance(errors, int):
                err_count = errors
            if isinstance(warnings, list):
                warn_count = len(warnings)
            elif isinstance(warnings, int):
                warn_count = warnings
        return {
            "status": "PASS" if err_count == 0 else "FAIL",
            "reason": "microsoft_authoring_cli_validated" if err_count == 0 else "authoring_errors_present",
            "errors": err_count,
            "warnings": warn_count,
        }
    return {
        "status": "FAIL",
        "reason": f"authoring CLI exited {proc.returncode}: {sanitize_text((proc.stderr or raw_out)[:300])}",
        "errors": 1,
        "warnings": None,
    }


class MockCaptureAdapter(CaptureAdapter):
    """Deterministic offline capture adapter for unit tests (never claims native Desktop proof)."""

    name = "mock_capture"

    def capture_pages(
        self,
        *,
        pbip_path: Path,
        pages: list[str],
        out_dir: Path,
    ) -> dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        captured: dict[str, dict[str, Any]] = {}
        total_bytes = 0
        for idx, page_id in enumerate(pages, start=1):
            filename = f"{idx:02d}-{page_id}.png"
            dest = out_dir / filename
            dest.write_bytes(_MOCK_PNG_BYTES)
            total_bytes += len(_MOCK_PNG_BYTES)
            captured[page_id] = {
                "file": filename,
                "sha256": sha256_bytes(_MOCK_PNG_BYTES),
                "bytes": len(_MOCK_PNG_BYTES),
                "synthetic_mock": True,
            }
        return {
            "status": "mock_captured",
            "native_desktop": False,
            "pages": captured,
            "screenshot_count": len(captured),
            "screenshot_bytes": total_bytes,
        }


class DesktopBridgeCaptureAdapter(CaptureAdapter):
    """Opt-in capture adapter invoking official `@microsoft/powerbi-desktop-bridge-cli`."""

    name = "desktop_bridge"

    def __init__(self, *, pid: int | None = None, scale: int = 1, wait_seconds: int = 60) -> None:
        self.pid = pid
        self.scale = scale
        self.wait_seconds = wait_seconds

    def capture_pages(
        self,
        *,
        pbip_path: Path,
        pages: list[str],
        out_dir: Path,
    ) -> dict[str, Any]:
        exe = shutil.which("powerbi-desktop")
        if not exe:
            return {
                "status": "NOT_RUN",
                "native_desktop": False,
                "reason": "powerbi-desktop CLI not found on PATH",
                "pages": {},
                "screenshot_count": 0,
                "screenshot_bytes": 0,
            }
        if self.pid is None:
            return {
                "status": "NOT_RUN",
                "native_desktop": False,
                "reason": "explicit Desktop PID required for safe capture",
                "pages": {},
                "screenshot_count": 0,
                "screenshot_bytes": 0,
            }
        out_dir.mkdir(parents=True, exist_ok=True)
        captured: dict[str, dict[str, Any]] = {}
        total_bytes = 0
        for idx, page_id in enumerate(pages, start=1):
            filename = f"{idx:02d}-{page_id}.png"
            dest = out_dir / filename
            proc = subprocess.run(
                [
                    exe,
                    "screenshot",
                    page_id,
                    "--pid",
                    str(self.pid),
                    "--output",
                    str(dest),
                    "--scale",
                    str(self.scale),
                    "--wait-seconds",
                    str(self.wait_seconds),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.wait_seconds + 30,
                check=False,
            )
            if proc.returncode != 0 or not dest.is_file():
                return {
                    "status": "FAIL",
                    "native_desktop": True,
                    "reason": sanitize_text((proc.stderr or proc.stdout or f"exit {proc.returncode}")[:300]),
                    "pages": captured,
                    "screenshot_count": len(captured),
                    "screenshot_bytes": total_bytes,
                }
            raw = dest.read_bytes()
            total_bytes += len(raw)
            captured[page_id] = {
                "file": filename,
                "sha256": sha256_bytes(raw),
                "bytes": len(raw),
                "synthetic_mock": False,
            }
        return {
            "status": "PASS",
            "native_desktop": True,
            "pages": captured,
            "screenshot_count": len(captured),
            "screenshot_bytes": total_bytes,
        }
