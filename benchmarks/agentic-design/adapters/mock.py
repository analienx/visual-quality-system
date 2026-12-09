"""Deterministic offline mock agent adapter for unit tests and zero-cost smoke runs."""
from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from common import resolve_pbip_parts

from . import AgentAdapter, AgentRunResult, UsageAccounting


class MockAgentAdapter(AgentAdapter):
    """Offline mock agent supporting normal, non-adopting, broken, timeout, and flake modes."""

    name = "mock"

    def __init__(self, *, mode: str = "normal", mode_by_arm: dict[str, str] | None = None) -> None:
        self.mode = mode
        self.mode_by_arm = dict(mode_by_arm or {})

    def _effective_mode(self, arm: str) -> str:
        return self.mode_by_arm.get(arm, self.mode)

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
        t0 = time.monotonic()
        mode = self._effective_mode(arm)
        events: list[dict[str, Any]] = [
            {"type": "session_start", "arm": arm, "mode": mode, "attempt": attempt_index}
        ]

        if mode == "infra_flake_once" and attempt_index == 1:
            return AgentRunResult(
                status="infra_error",
                stop_reason="simulated_transient_network_503",
                model_id_reported=model or "mock-frontier-v1",
                provider_reported="mock",
                wall_seconds=round(time.monotonic() - t0, 4),
                vqs_adopted=False,
                usage=UsageAccounting(
                    input_tokens=400,
                    output_tokens=50,
                    reasoning_tokens=0,
                    total_tokens=450,
                    reasoning_included_in_output=True,
                    provenance="mock",
                    cost_usd=0.01,
                    pricing_version="mock-v1",
                ),
                events=events + [{"type": "error", "kind": "infra_error"}],
                error="simulated HTTP 503 upstream timeout",
            )

        if mode == "timeout":
            return AgentRunResult(
                status="timeout",
                stop_reason="wall_time_cap_reached",
                model_id_reported=model or "mock-frontier-v1",
                provider_reported="mock",
                wall_seconds=float(wall_seconds_cap),
                vqs_adopted=False,
                usage=UsageAccounting(
                    input_tokens=1500,
                    output_tokens=300,
                    reasoning_tokens=100,
                    total_tokens=1800,
                    reasoning_included_in_output=True,
                    provenance="mock",
                    cost_usd=0.05,
                    pricing_version="mock-v1",
                ),
                events=events + [{"type": "timeout"}],
                error="exceeded wall_seconds_cap",
            )

        if mode == "design_failure":
            return AgentRunResult(
                status="agent_error",
                stop_reason="agent_unable_to_complete_design",
                model_id_reported=model or "mock-frontier-v1",
                provider_reported="mock",
                wall_seconds=round(time.monotonic() - t0, 4),
                vqs_adopted=arm == "B",
                usage=UsageAccounting(
                    input_tokens=1200,
                    output_tokens=200,
                    reasoning_tokens=50,
                    total_tokens=1400,
                    reasoning_included_in_output=True,
                    provenance="mock",
                    cost_usd=0.03,
                    pricing_version="mock-v1",
                    vqs_calls=1 if arm == "B" else 0,
                ),
                events=events + [{"type": "agent_error"}],
                error="mock design failure",
            )

        parts = resolve_pbip_parts(pbip_path)
        report_dir = parts["report_dir"]
        model_dir = parts["model_dir"]
        assert report_dir is not None

        if checkpoint_cb:
            checkpoint_cb(0.25)

        if mode == "broken_pbir":
            target = next((report_dir / "definition" / "pages").rglob("visual.json"), None)
            if target is not None:
                target.write_text("{broken json", encoding="utf-8")
            events.append({"type": "edit", "action": "corrupted_visual_json"})
        elif mode == "delete_protected":
            protected = (
                report_dir
                / "definition"
                / "pages"
                / "Executive_overview"
                / "visuals"
                / "card-096ca6e7"
                / "visual.json"
            )
            if protected.is_file():
                protected.unlink()
            events.append({"type": "edit", "action": "deleted_protected_visual"})
        elif mode == "tamper_model" and model_dir is not None:
            tmdl = next((model_dir / "definition" / "tables").glob("*.tmdl"), None)
            if tmdl is not None:
                tmdl.write_text(
                    tmdl.read_text(encoding="utf-8") + "\n// unauthorized model edit\n",
                    encoding="utf-8",
                )
            events.append({"type": "edit", "action": "tampered_model_tmdl"})
        else:
            # Clean, deterministic presentation-only coordinate rounding on Executive_overview
            visual_path = (
                report_dir
                / "definition"
                / "pages"
                / "Executive_overview"
                / "visuals"
                / "cd368855f0cc75592aed"
                / "visual.json"
            )
            if visual_path.is_file():
                doc = json.loads(visual_path.read_text(encoding="utf-8"))
                pos = doc.get("position")
                if isinstance(pos, dict):
                    for axis in ("x", "y"):
                        if isinstance(pos.get(axis), (int, float)):
                            pos[axis] = round(pos[axis]) if arm == "B" else math.floor(pos[axis])
                    visual_path.write_text(
                        json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
            events.append({"type": "edit", "action": "rounded_visual_geometry"})

        if checkpoint_cb:
            checkpoint_cb(0.5)
            checkpoint_cb(0.75)

        vqs_adopted = arm == "B" and mode != "b_declines_vqs"
        if vqs_adopted:
            events.append({"type": "tool_call", "tool": "vqs_design", "args": {"propose": True}})

        if mode == "opaque_harness":
            usage = UsageAccounting(
                input_tokens=None,
                output_tokens=None,
                reasoning_tokens=None,
                vision_tokens=None,
                cached_tokens=None,
                total_tokens=None,
                reasoning_included_in_output=None,
                provenance="unavailable_opaque_harness",
                cost_usd=None,
                pricing_version=None,
                tool_calls_by_type={"edit": 1, **({"vqs": 1} if vqs_adopted else {})},
                vqs_calls=1 if vqs_adopted else 0,
                repair_attempts=1,
            )
        else:
            in_tok = 3200 if arm == "A" else 2800
            out_tok = 1100 if arm == "A" else 900
            reason_tok = 300 if arm == "A" else 250
            usage = UsageAccounting(
                input_tokens=in_tok,
                output_tokens=out_tok,
                reasoning_tokens=reason_tok,
                vision_tokens=0,
                cached_tokens=400,
                total_tokens=in_tok + out_tok,
                reasoning_included_in_output=True,
                provenance="mock",
                cost_usd=0.08 if arm == "A" else 0.06,
                pricing_version="mock-v1",
                tool_calls_by_type={"edit": 1, **({"vqs": 1} if vqs_adopted else {})},
                vqs_calls=1 if vqs_adopted else 0,
                repair_attempts=1,
            )

        if checkpoint_cb:
            checkpoint_cb(1.0)

        return AgentRunResult(
            status="completed",
            stop_reason="agent_declared_complete",
            model_id_reported=model or "mock-frontier-v1",
            provider_reported="mock",
            wall_seconds=round(time.monotonic() - t0, 4),
            vqs_adopted=vqs_adopted,
            usage=usage,
            events=events,
            final_message=f"Mock {arm} run completed ({mode}).",
            error=None,
        )
