"""Thin adapter interfaces for Issue #220 agentic design benchmark."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class UsageAccounting:
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    vision_tokens: int | None = None
    cached_tokens: int | None = None
    total_tokens: int | None = None
    reasoning_included_in_output: bool | None = None
    provenance: str = "unavailable"
    cost_usd: float | None = None
    currency: str = "USD"
    pricing_version: str | None = None
    subagent_calls: int = 0
    tool_calls_by_type: dict[str, int] = field(default_factory=dict)
    vqs_calls: int = 0
    capture_calls: int = 0
    repair_attempts: int = 0
    reversions: int = 0
    desktop_launches: int = 0
    reloads: int = 0
    screenshots_captured: int = 0
    screenshot_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AgentRunResult:
    status: str  # completed | timeout | infra_error | agent_error | budget_exceeded
    stop_reason: str
    model_id_reported: str | None
    provider_reported: str | None
    wall_seconds: float
    vqs_adopted: bool
    usage: UsageAccounting
    events: list[dict[str, Any]] = field(default_factory=list)
    final_message: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["usage"] = self.usage.to_dict()
        return data


class AgentAdapter:
    """Thin provider-independent execution interface for a single isolated arm run."""

    name: str = "base"

    def run_arm(
        self,
        *,
        arm: str,
        prompt: str,
        workspace_dir: Path,
        pbip_path: Path,
        model: str | None,
        reasoning_effort: str | None,
        wall_seconds_cap: int,
        max_cost_usd: float,
        checkpoint_cb: Callable[[float], None] | None = None,
        attempt_index: int = 1,
    ) -> AgentRunResult:
        raise NotImplementedError


class CaptureAdapter:
    """Thin independent capture surface shared identically by both arms."""

    name: str = "base_capture"

    def capture_pages(
        self,
        *,
        pbip_path: Path,
        pages: list[str],
        out_dir: Path,
    ) -> dict[str, Any]:
        raise NotImplementedError
