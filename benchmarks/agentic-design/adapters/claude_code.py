"""Thin Claude Code CLI adapter enforcing strict A/B MCP and PATH isolation.

Supports both API-key and monthly-subscriber OAuth (`claude.ai`) sessions by
using `--setting-sources ""`, `--disable-slash-commands`, `--no-chrome`,
`--no-session-persistence`, and `--strict-mcp-config` (instead of `--bare`,
which refuses OAuth login).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from common import sanitize_payload, sanitize_text

from . import AgentAdapter, AgentRunResult, UsageAccounting


def parse_claude_stream_json(stdout_text: str | bytes) -> dict[str, Any]:
    """Parse Claude Code stream-json lines without double-counting thinking tokens.

    When a run is terminated by a wall-time cap before Claude Code emits a final
    ``type == "result"`` summary event, falls back to summing deduplicated per-message
    ``assistant`` turn usage with ``provenance == "provider_partial_timeout_stream"``.
    """
    if isinstance(stdout_text, bytes):
        stdout_text = stdout_text.decode("utf-8", errors="replace")
    events: list[dict[str, Any]] = []
    tool_counts: dict[str, int] = {}
    vqs_calls = 0
    model_id: str | None = None
    cost_usd: float | None = None
    cost_basis: str | None = None
    api_key_source: str | None = None
    input_tokens: int | None = None
    uncached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None
    num_turns: int | None = None
    subagent_calls = 0
    final_message = ""
    saw_result = False
    assistant_usage_by_msg: dict[str, dict[str, Any]] = {}
    anon_msg_idx = 0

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
        if etype == "system":
            if isinstance(item.get("model"), str):
                model_id = item["model"]
            if isinstance(item.get("apiKeySource"), str):
                api_key_source = item["apiKeySource"]
        if etype == "assistant" and isinstance(item.get("message"), dict):
            msg = item["message"]
            if isinstance(msg.get("model"), str):
                model_id = msg["model"]
            m_usage = msg.get("usage")
            if isinstance(m_usage, dict):
                mid = msg.get("id")
                if not isinstance(mid, str) or not mid:
                    anon_msg_idx += 1
                    mid = f"_anon_{anon_msg_idx}"
                assistant_usage_by_msg[mid] = m_usage
            for block in msg.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tname = str(block.get("name", "unknown"))
                    tool_counts[tname] = tool_counts.get(tname, 0) + 1
                    inp_str = json.dumps(block.get("input", {}), sort_keys=True)
                    if "vqs" in tname.lower() or "vqs " in inp_str.lower() or "vqs.mcp" in inp_str.lower():
                        vqs_calls += 1
        if etype == "result":
            saw_result = True
            if isinstance(item.get("result"), str):
                final_message = sanitize_text(item["result"])
            if isinstance(item.get("total_cost_usd"), (int, float)):
                cost_usd = float(item["total_cost_usd"])
            if isinstance(item.get("num_turns"), int):
                num_turns = item["num_turns"]
            sstats = item.get("subagent_stats")
            if isinstance(sstats, dict) and isinstance(sstats.get("spawned"), int):
                subagent_calls = sstats["spawned"]
            musage = item.get("modelUsage")
            if isinstance(musage, dict):
                for m_name, m_info in musage.items():
                    if isinstance(m_info, dict):
                        if isinstance(m_info.get("canonicalModel"), str):
                            model_id = m_info["canonicalModel"]
                        elif model_id is None:
                            model_id = str(m_name)
                        if isinstance(m_info.get("costBasis"), str):
                            cost_basis = m_info["costBasis"]
                        if isinstance(m_info.get("thinkingTokens"), int):
                            reasoning_tokens = m_info["thinkingTokens"]
            usage = item.get("usage")
            if isinstance(usage, dict):
                raw_in = usage.get("input_tokens")
                raw_out = usage.get("output_tokens")
                cache_read = usage.get("cache_read_input_tokens", 0) or 0
                cache_create = usage.get("cache_creation_input_tokens", 0) or 0
                out_details = usage.get("output_tokens_details")
                if isinstance(out_details, dict) and isinstance(out_details.get("thinking_tokens"), int):
                    reasoning_tokens = out_details["thinking_tokens"]
                if isinstance(raw_in, int):
                    uncached_input_tokens = raw_in
                    input_tokens = raw_in + int(cache_read) + int(cache_create)
                if isinstance(raw_out, int):
                    output_tokens = raw_out
                cached_tokens = int(cache_read) + int(cache_create)

    partial_fallback = False
    if not saw_result and assistant_usage_by_msg:
        sum_raw_in = 0
        sum_out = 0
        sum_cache = 0
        sum_think = 0
        saw_think = False
        saw_any_io = False
        for m_usage in assistant_usage_by_msg.values():
            raw_in = m_usage.get("input_tokens")
            raw_out = m_usage.get("output_tokens")
            cache_read = m_usage.get("cache_read_input_tokens", 0) or 0
            cache_create = m_usage.get("cache_creation_input_tokens", 0) or 0
            if isinstance(raw_in, int) or isinstance(raw_out, int):
                saw_any_io = True
            if isinstance(raw_in, int):
                sum_raw_in += raw_in
            if isinstance(raw_out, int):
                sum_out += raw_out
            sum_cache += int(cache_read) + int(cache_create)
            out_details = m_usage.get("output_tokens_details")
            if isinstance(out_details, dict) and isinstance(out_details.get("thinking_tokens"), int):
                sum_think += out_details["thinking_tokens"]
                saw_think = True
        if saw_any_io:
            partial_fallback = True
            uncached_input_tokens = sum_raw_in
            cached_tokens = sum_cache
            input_tokens = sum_raw_in + sum_cache
            output_tokens = sum_out
            if saw_think:
                reasoning_tokens = sum_think
            if num_turns is None:
                num_turns = len(assistant_usage_by_msg)

    total_tokens = (
        (input_tokens + output_tokens)
        if (input_tokens is not None and output_tokens is not None)
        else None
    )
    if total_tokens is None:
        provenance = "unavailable"
    elif partial_fallback:
        provenance = "provider_partial_timeout_stream"
    elif api_key_source == "none" and cost_basis == "list":
        provenance = "provider_exact_subscription_list_cost"
    else:
        provenance = "provider_exact"

    return {
        "events": events,
        "tool_counts": tool_counts,
        "vqs_calls": vqs_calls,
        "model_id": model_id,
        "cost_usd": cost_usd,
        "cost_basis": cost_basis,
        "api_key_source": api_key_source,
        "provenance": provenance,
        "uncached_input_tokens": uncached_input_tokens,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "reasoning_tokens": reasoning_tokens,
        "cached_tokens": cached_tokens,
        "total_tokens": total_tokens,
        "num_turns": num_turns,
        "subagent_calls": subagent_calls,
        "final_message": final_message,
    }


class ClaudeCodeAdapter(AgentAdapter):
    """Non-interactive Claude Code CLI adapter with OAuth-compatible strict A/B isolation."""

    name = "claude_code"

    def __init__(
        self,
        *,
        arm_a_bin_dir: Path | None = None,
        arm_b_bin_dir: Path | None = None,
        arm_b_python: Path | None = None,
        use_bare: bool = False,
        permission_mode: str = "bypassPermissions",
    ) -> None:
        self.arm_a_bin_dir = Path(arm_a_bin_dir) if arm_a_bin_dir else None
        self.arm_b_bin_dir = Path(arm_b_bin_dir) if arm_b_bin_dir else None
        self.arm_b_python = Path(arm_b_python) if arm_b_python else None
        self.use_bare = use_bare
        self.permission_mode = permission_mode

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
            vqs_py = str(self.arm_b_python) if self.arm_b_python else sys.executable
            mcp_servers["vqs"] = {"command": vqs_py, "args": ["-m", "vqs.mcp"]}
        cmd = [
            exe,
            "--print",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--mcp-config",
            json.dumps({"mcpServers": mcp_servers}),
            "--setting-sources",
            "",
            "--disable-slash-commands",
            "--no-chrome",
            "--permission-mode",
            self.permission_mode,
            "--output-format",
            "stream-json",
            "--verbose",
        ]
        if self.use_bare:
            cmd.append("--bare")
            cmd.extend(["--max-budget-usd", f"{max_cost_usd:.2f}"])
        if model:
            cmd.extend(["--model", model])
        if reasoning_effort:
            cmd.extend(["--effort", reasoning_effort])
        return cmd

    def build_env(self, *, arm: str) -> dict[str, str]:
        env = dict(os.environ)
        path_entries = [p for p in env.get("PATH", "").split(os.pathsep) if p]
        if arm == "A":
            # Prevent Arm A from accidentally invoking a globally installed vqs binary.
            filtered = [
                p for p in path_entries
                if not ((Path(p) / "vqs.exe").is_file() or (Path(p) / "vqs").is_file())
            ]
            if self.arm_a_bin_dir is not None:
                filtered = [str(self.arm_a_bin_dir), *filtered]
            env["PATH"] = os.pathsep.join(filtered)
        elif arm == "B" and self.arm_b_bin_dir is not None:
            env["PATH"] = os.pathsep.join([str(self.arm_b_bin_dir), *path_entries])
        return env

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
        env = self.build_env(arm=arm)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                cwd=str(workspace_dir),
                env=env,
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
                    reasoning_tokens=parsed["reasoning_tokens"],
                    cached_tokens=parsed["cached_tokens"],
                    total_tokens=parsed["total_tokens"],
                    reasoning_included_in_output=True,
                    provenance=parsed["provenance"],
                    cost_usd=parsed["cost_usd"],
                    pricing_version=parsed["cost_basis"],
                    subagent_calls=parsed["subagent_calls"],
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
                reasoning_tokens=parsed["reasoning_tokens"],
                cached_tokens=parsed["cached_tokens"],
                total_tokens=parsed["total_tokens"],
                reasoning_included_in_output=True,
                provenance=parsed["provenance"],
                cost_usd=parsed["cost_usd"],
                pricing_version=parsed["cost_basis"],
                subagent_calls=parsed["subagent_calls"],
                tool_calls_by_type=parsed["tool_counts"],
                vqs_calls=parsed["vqs_calls"],
            ),
            events=parsed["events"],
            final_message=parsed["final_message"],
            error=None if proc.returncode == 0 else sanitize_text((proc.stderr or "")[:500]),
        )
