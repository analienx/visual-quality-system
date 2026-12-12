"""Thin Codex CLI adapter enforcing strict A/B isolation via --ignore-user-config."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from common import sanitize_payload, sanitize_text

from . import AgentAdapter, AgentRunResult, UsageAccounting


def parse_codex_jsonl(stdout_text: str) -> dict[str, Any]:
    """Parse Codex exec --json JSONL events with nullable usage preservation."""
    events: list[dict[str, Any]] = []
    tool_counts: dict[str, int] = {}
    vqs_calls = 0
    input_tokens = 0
    output_tokens = 0
    cached_tokens = 0
    saw_usage = False
    final_message = ""

    for line in stdout_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict):
            continue
        events.append(sanitize_payload(item))
        etype = item.get("type")
        if etype == "item.completed" and isinstance(item.get("item"), dict):
            sub = item["item"]
            stype = str(sub.get("type", "unknown"))
            tool_counts[stype] = tool_counts.get(stype, 0) + 1
            raw_text = json.dumps(sub, sort_keys=True)
            if "vqs" in raw_text.lower():
                vqs_calls += 1
            if stype == "agent_message" and isinstance(sub.get("text"), str):
                final_message = sanitize_text(sub["text"])
        if etype == "turn.completed" and isinstance(item.get("usage"), dict):
            u = item["usage"]
            if isinstance(u.get("input_tokens"), int):
                input_tokens += u["input_tokens"]
                saw_usage = True
            if isinstance(u.get("output_tokens"), int):
                output_tokens += u["output_tokens"]
                saw_usage = True
            if isinstance(u.get("cached_input_tokens"), int):
                cached_tokens += u["cached_input_tokens"]

    return {
        "events": events,
        "tool_counts": tool_counts,
        "vqs_calls": vqs_calls,
        "input_tokens": input_tokens if saw_usage else None,
        "output_tokens": output_tokens if saw_usage else None,
        "cached_tokens": cached_tokens if saw_usage else None,
        "total_tokens": (input_tokens + output_tokens) if saw_usage else None,
        "final_message": final_message,
    }


class CodexCliAdapter(AgentAdapter):
    """Non-interactive Codex CLI adapter using --ephemeral and --ignore-user-config."""

    name = "codex_cli"

    def build_command(
        self,
        *,
        arm: str,
        workspace_dir: Path,
        model: str | None,
        reasoning_effort: str | None,
    ) -> list[str]:
        exe = shutil.which("codex") or "codex"
        cmd = [
            exe,
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--skip-git-repo-check",
            "--json",
            "-s",
            "workspace-write",
            "-C",
            str(workspace_dir),
        ]
        if model:
            cmd.extend(["-m", model])
        if reasoning_effort:
            cmd.extend(["-c", f'model_reasoning_effort="{reasoning_effort}"'])
        if arm == "B":
            py_esc = sys.executable.replace("\\", "\\\\")
            cmd.extend(["-c", f'mcp_servers.vqs.command="{py_esc}"'])
            cmd.extend(["-c", 'mcp_servers.vqs.args=["-m","vqs.mcp"]'])
        cmd.append("-")
        return cmd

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
        exe = shutil.which("codex")
        if not exe:
            return AgentRunResult(
                status="infra_error",
                stop_reason="codex_cli_not_installed",
                model_id_reported=model,
                provider_reported="openai",
                wall_seconds=0.0,
                vqs_adopted=False,
                usage=UsageAccounting(provenance="unavailable"),
                error="codex CLI not found on PATH",
            )
        cmd = self.build_command(
            arm=arm,
            workspace_dir=workspace_dir,
            model=model,
            reasoning_effort=reasoning_effort,
        )
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                cwd=str(workspace_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=wall_seconds_cap,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            parsed = parse_codex_jsonl(exc.stdout or "")
            return AgentRunResult(
                status="timeout",
                stop_reason="wall_time_cap_reached",
                model_id_reported=model,
                provider_reported="openai",
                wall_seconds=round(time.monotonic() - t0, 3),
                vqs_adopted=parsed["vqs_calls"] > 0,
                usage=UsageAccounting(
                    input_tokens=parsed["input_tokens"],
                    output_tokens=parsed["output_tokens"],
                    cached_tokens=parsed["cached_tokens"],
                    total_tokens=parsed["total_tokens"],
                    provenance="provider_exact" if parsed["total_tokens"] is not None else "unavailable",
                    cost_usd=None,
                    tool_calls_by_type=parsed["tool_counts"],
                    vqs_calls=parsed["vqs_calls"],
                ),
                events=parsed["events"],
                error="wall_seconds_cap expired",
            )

        elapsed = round(time.monotonic() - t0, 3)
        parsed = parse_codex_jsonl(proc.stdout or "")
        if checkpoint_cb:
            checkpoint_cb(1.0)
        status = "completed" if proc.returncode == 0 else "agent_error"
        return AgentRunResult(
            status=status,
            stop_reason="process_exit_0" if proc.returncode == 0 else f"process_exit_{proc.returncode}",
            model_id_reported=model,
            provider_reported="openai",
            wall_seconds=elapsed,
            vqs_adopted=parsed["vqs_calls"] > 0,
            usage=UsageAccounting(
                input_tokens=parsed["input_tokens"],
                output_tokens=parsed["output_tokens"],
                cached_tokens=parsed["cached_tokens"],
                total_tokens=parsed["total_tokens"],
                provenance="provider_exact" if parsed["total_tokens"] is not None else "unavailable",
                cost_usd=None,
                tool_calls_by_type=parsed["tool_counts"],
                vqs_calls=parsed["vqs_calls"],
            ),
            events=parsed["events"],
            final_message=parsed["final_message"],
            error=None if proc.returncode == 0 else sanitize_text((proc.stderr or "")[:500]),
        )
