"""Thin Claude Code CLI adapter enforcing strict A/B MCP isolation."""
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


def parse_claude_stream_json(stdout_text: str) -> dict[str, Any]:
    """Parse Claude Code stream-json lines without double-counting reasoning tokens."""
    events: list[dict[str, Any]] = []
    tool_counts: dict[str, int] = {}
    vqs_calls = 0
    model_id: str | None = None
    cost_usd: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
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
        if etype == "system" and isinstance(item.get("model"), str):
            model_id = item["model"]
        if etype == "assistant" and isinstance(item.get("message"), dict):
            msg = item["message"]
            if isinstance(msg.get("model"), str):
                model_id = msg["model"]
            for block in msg.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tname = str(block.get("name", "unknown"))
                    tool_counts[tname] = tool_counts.get(tname, 0) + 1
                    inp_str = json.dumps(block.get("input", {}), sort_keys=True)
                    if "vqs" in tname.lower() or "vqs " in inp_str.lower():
                        vqs_calls += 1
        if etype == "result":
            if isinstance(item.get("result"), str):
                final_message = sanitize_text(item["result"])
            if isinstance(item.get("total_cost_usd"), (int, float)):
                cost_usd = float(item["total_cost_usd"])
            usage = item.get("usage")
            if isinstance(usage, dict):
                raw_in = usage.get("input_tokens")
                raw_out = usage.get("output_tokens")
                cache_read = usage.get("cache_read_input_tokens", 0) or 0
                cache_create = usage.get("cache_creation_input_tokens", 0) or 0
                if isinstance(raw_in, int):
                    input_tokens = raw_in + int(cache_read) + int(cache_create)
                if isinstance(raw_out, int):
                    output_tokens = raw_out
                cached_tokens = int(cache_read) + int(cache_create)

    total_tokens = (
        (input_tokens + output_tokens)
        if (input_tokens is not None and output_tokens is not None)
        else None
    )
    return {
        "events": events,
        "tool_counts": tool_counts,
        "vqs_calls": vqs_calls,
        "model_id": model_id,
        "cost_usd": cost_usd,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_tokens": cached_tokens,
        "total_tokens": total_tokens,
        "final_message": final_message,
    }


class ClaudeCodeAdapter(AgentAdapter):
    """Non-interactive Claude Code CLI adapter using --bare and --strict-mcp-config."""

    name = "claude_code"

    def build_command(
        self,
        *,
        arm: str,
        model: str | None,
        reasoning_effort: str | None,
        max_cost_usd: float,
    ) -> list[str]:
        exe = shutil.which("claude") or "claude"
        mcp_servers: dict[str, Any] = {}
        if arm == "B":
            mcp_servers["vqs"] = {"command": sys.executable, "args": ["-m", "vqs.mcp"]}
        cmd = [
            exe,
            "--print",
            "--bare",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--mcp-config",
            json.dumps({"mcpServers": mcp_servers}),
            "--output-format",
            "stream-json",
            "--verbose",
            "--max-budget-usd",
            f"{max_cost_usd:.2f}",
        ]
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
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
        exe = shutil.which("claude")
        if not exe:
            return AgentRunResult(
                status="infra_error",
                stop_reason="claude_cli_not_installed",
                model_id_reported=model,
                provider_reported="anthropic",
                wall_seconds=0.0,
                vqs_adopted=False,
                usage=UsageAccounting(provenance="unavailable"),
                error="claude CLI not found on PATH",
            )
        cmd = self.build_command(
            arm=arm,
            model=model,
            reasoning_effort=reasoning_effort,
            max_cost_usd=max_cost_usd,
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
            parsed = parse_claude_stream_json(exc.stdout or "")
            return AgentRunResult(
                status="timeout",
                stop_reason="wall_time_cap_reached",
                model_id_reported=parsed["model_id"] or model,
                provider_reported="anthropic",
                wall_seconds=round(time.monotonic() - t0, 3),
                vqs_adopted=parsed["vqs_calls"] > 0,
                usage=UsageAccounting(
                    input_tokens=parsed["input_tokens"],
                    output_tokens=parsed["output_tokens"],
                    cached_tokens=parsed["cached_tokens"],
                    total_tokens=parsed["total_tokens"],
                    provenance="provider_exact" if parsed["total_tokens"] is not None else "unavailable",
                    cost_usd=parsed["cost_usd"],
                    tool_calls_by_type=parsed["tool_counts"],
                    vqs_calls=parsed["vqs_calls"],
                ),
                events=parsed["events"],
                error="wall_seconds_cap expired",
            )

        elapsed = round(time.monotonic() - t0, 3)
        parsed = parse_claude_stream_json(proc.stdout or "")
        if checkpoint_cb:
            checkpoint_cb(1.0)
        status = "completed" if proc.returncode == 0 else "agent_error"
        return AgentRunResult(
            status=status,
            stop_reason="process_exit_0" if proc.returncode == 0 else f"process_exit_{proc.returncode}",
            model_id_reported=parsed["model_id"] or model,
            provider_reported="anthropic",
            wall_seconds=elapsed,
            vqs_adopted=parsed["vqs_calls"] > 0,
            usage=UsageAccounting(
                input_tokens=parsed["input_tokens"],
                output_tokens=parsed["output_tokens"],
                cached_tokens=parsed["cached_tokens"],
                total_tokens=parsed["total_tokens"],
                reasoning_included_in_output=True,
                provenance="provider_exact" if parsed["total_tokens"] is not None else "unavailable",
                cost_usd=parsed["cost_usd"],
                tool_calls_by_type=parsed["tool_counts"],
                vqs_calls=parsed["vqs_calls"],
            ),
            events=parsed["events"],
            final_message=parsed["final_message"],
            error=None if proc.returncode == 0 else sanitize_text((proc.stderr or "")[:500]),
        )
