"""Shared utilities for the Issue #220 agentic design benchmark harness.

Standalone pure-Python stdlib helpers (no dependency on VQS internals so
Arm A can run in environments where VQS is absent).
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BENCHMARK_ROOT = Path(__file__).resolve().parent
REPO_ROOT = BENCHMARK_ROOT.parents[1]

_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"'<>|]+|/(?:Users|home|tmp|var|private)/[^\s\"'<>|]+)"
)
_SECRET_RE = re.compile(
    r"(?:"
    r"sk-ant-[A-Za-z0-9_-]{12,}"
    r"|sk-[A-Za-z0-9_-]{16,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|Bearer\s+[A-Za-z0-9._\-]{16,}"
    r")"
)


class BenchmarkDataError(ValueError):
    """Raised when a manifest, record, oracle, or PBIR file is malformed."""


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def load_json(path: Path) -> Any:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise BenchmarkDataError(f"unreadable JSON file: {path}: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BenchmarkDataError(f"malformed JSON file: {path}: {exc}") from exc


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def sanitize_text(text: str) -> str:
    cleaned = _SECRET_RE.sub("<REDACTED_SECRET>", text)
    cleaned = _PATH_RE.sub("<REDACTED_PATH>", cleaned)
    return cleaned


def sanitize_payload(value: Any) -> Any:
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, list):
        return [sanitize_payload(item) for item in value]
    if isinstance(value, dict):
        return {str(k): sanitize_payload(v) for k, v in value.items()}
    return value


def fs_path(path: Path) -> Path:
    """Apply Windows extended-length prefix when nested PBIR paths approach MAX_PATH."""
    resolved = path.resolve()
    text = str(resolved)
    if sys.platform == "win32" and len(text) >= 220 and not text.startswith("\\\\?\\"):
        return Path("\\\\?\\" + text)
    return resolved


def hash_directory(
    directory: Path,
    *,
    exclude_dirs: tuple[str, ...] = (".pbi", "__pycache__", ".git"),
    exclude_suffixes: tuple[str, ...] = (".abf", ".tmp", ".log"),
) -> str:
    walk_root = fs_path(directory)
    if not walk_root.is_dir():
        raise BenchmarkDataError(f"expected directory for hashing: {directory}")
    hasher = hashlib.sha256()
    files: list[tuple[str, Path]] = []
    for root, dirs, filenames in os.walk(walk_root):
        dirs[:] = sorted(d for d in dirs if d not in exclude_dirs)
        root_path = Path(root)
        for name in sorted(filenames):
            if any(name.lower().endswith(sfx) for sfx in exclude_suffixes):
                continue
            full = root_path / name
            rel = full.relative_to(walk_root).as_posix()
            files.append((rel, full))
    files.sort(key=lambda item: item[0])
    for rel, full in files:
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(full.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()


def resolve_pbip_parts(pbip_path: Path) -> dict[str, Path | None]:
    """Resolve `.pbip`, `.Report`, and `.SemanticModel` without importing VQS."""
    pbip_path = Path(pbip_path)
    if not pbip_path.is_file():
        raise BenchmarkDataError(f"PBIP file not found: {pbip_path}")
    doc = load_json(pbip_path)
    if not isinstance(doc, dict) or not isinstance(doc.get("artifacts"), list):
        raise BenchmarkDataError(f"invalid PBIP schema in {pbip_path}")
    report_dir: Path | None = None
    for artifact in doc["artifacts"]:
        if isinstance(artifact, dict) and isinstance(artifact.get("report"), dict):
            rel = artifact["report"].get("path")
            if isinstance(rel, str) and rel.strip():
                report_dir = (pbip_path.parent / rel).resolve()
                break
    if report_dir is None or not report_dir.is_dir():
        raise BenchmarkDataError(f"could not resolve report directory from {pbip_path}")

    model_dir: Path | None = None
    pbir_file = report_dir / "definition.pbir"
    if pbir_file.is_file():
        pbir = load_json(pbir_file)
        if isinstance(pbir, dict):
            ds = pbir.get("datasetReference")
            if isinstance(ds, dict) and isinstance(ds.get("byPath"), dict):
                rel_model = ds["byPath"].get("path")
                if isinstance(rel_model, str) and rel_model.strip():
                    candidate = (report_dir / rel_model).resolve()
                    if candidate.is_dir():
                        model_dir = candidate
    if model_dir is None:
        sibling = pbip_path.parent / f"{pbip_path.stem}.SemanticModel"
        if sibling.is_dir():
            model_dir = sibling.resolve()

    cache_file: Path | None = None
    if model_dir is not None:
        candidate_cache = model_dir / ".pbi" / "cache.abf"
        if candidate_cache.is_file():
            cache_file = candidate_cache

    return {
        "pbip_file": pbip_path.resolve(),
        "report_dir": report_dir,
        "model_dir": model_dir,
        "cache_file": cache_file,
    }


def hash_pbip_project(pbip_path: Path) -> dict[str, str | None]:
    parts = resolve_pbip_parts(pbip_path)
    pbip_file = parts["pbip_file"]
    report_dir = parts["report_dir"]
    model_dir = parts["model_dir"]
    cache_file = parts["cache_file"]
    assert pbip_file is not None and report_dir is not None

    pbip_sha = sha256_bytes(pbip_file.read_bytes())
    report_sha = hash_directory(report_dir)
    model_sha = hash_directory(model_dir) if model_dir is not None else None
    cache_sha = sha256_bytes(cache_file.read_bytes()) if cache_file is not None else None
    combined = sha256_text(f"{pbip_sha}:{report_sha}:{model_sha or 'none'}")
    return {
        "pbip_sha256": pbip_sha,
        "report_source_sha256": report_sha,
        "model_source_sha256": model_sha,
        "data_cache_sha256": cache_sha,
        "combined_source_sha256": combined,
    }


def assign_pair_orders(
    task_ids: list[str],
    *,
    seed: int,
    repetitions: int = 1,
) -> list[dict[str, Any]]:
    """Generate deterministic, counterbalanced A/B pair execution orders."""
    if repetitions < 1:
        raise BenchmarkDataError("repetitions must be >= 1")
    if len(set(task_ids)) != len(task_ids):
        raise BenchmarkDataError("task_ids must be unique")

    rng = random.Random(seed)
    schedule: list[dict[str, Any]] = []
    for rep in range(1, repetitions + 1):
        ordered_tasks = list(task_ids)
        rng.shuffle(ordered_tasks)
        half = len(ordered_tasks) // 2
        orders = [("A", "B")] * half + [("B", "A")] * (len(ordered_tasks) - half)
        rng.shuffle(orders)
        for idx, (task_id, arm_order) in enumerate(zip(ordered_tasks, orders), start=1):
            schedule.append(
                {
                    "pair_id": f"{task_id}-r{rep:02d}",
                    "task_id": task_id,
                    "repetition": rep,
                    "pair_index": idx,
                    "seed": seed,
                    "arm_order": list(arm_order),
                }
            )
    return schedule


def _probe_cli_version(cmd: list[str], timeout: int = 15) -> str | None:
    exe = shutil.which(cmd[0])
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, *cmd[1:]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (proc.stdout or proc.stderr or "").strip()
    if not output:
        return None
    return sanitize_text(output.splitlines()[0].strip())


def collect_environment_inventory() -> dict[str, Any]:
    """Record actual installed tool versions without invoking paid models."""
    tools = {
        "vqs": _probe_cli_version(["vqs", "--version"]),
        "vqs_mcp_present": bool(shutil.which("vqs-mcp")),
        "powerbi_report_author": _probe_cli_version(["powerbi-report-author", "--version"]),
        "powerbi_desktop_bridge": _probe_cli_version(["powerbi-desktop", "--version"]),
        "powerbi_modeling_mcp": _probe_cli_version(["powerbi-modeling-mcp", "--version"]),
        "claude_cli": _probe_cli_version(["claude", "--version"]),
        "codex_cli": _probe_cli_version(["codex", "--version"]),
        "node": _probe_cli_version(["node", "--version"]),
    }
    return {
        "collected_at_utc": utc_now_iso(),
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": sys.version.split()[0],
        "tools": tools,
    }
