"""Reduce a native design benchmark directory to a path-free JSON summary.

Reads populate.json, design.json and run/details.json written by the
native-design-benchmark workflow. Keeps decisions, metrics and workspace
counters; drops file paths, images and report content. Diagnostic only.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_PATH = re.compile(r"[A-Za-z]:[\\/][^\s\"']*|/(?:home|tmp|Users)/[^\s\"']*")


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _scrub(value):
    if isinstance(value, str):
        return _PATH.sub("<path>", value)[:400]
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value[:24]]
    return value


def summarize(root):
    root = Path(root)
    populate = _load(root / "populate.json")
    design = _load(root / "design.json")
    details = _load(root / "run" / "details.json")
    repair = details.get("spacing_repair", {}) if isinstance(details, dict) else {}
    loop = repair.get("render_loop") if isinstance(repair, dict) else None
    loop = loop if isinstance(loop, dict) else {}
    attempts = [{k: a.get(k) for k in ("decision", "desktop", "desktop_fallback", "error")}
                for a in loop.get("attempts", []) if isinstance(a, dict)]
    return _scrub({
        "schema": "vqs.native-design-summary/1",
        "authority": "engineering_measurement_only",
        "populate": populate,
        "outcome": design.get("outcome") if isinstance(design, dict) else None,
        "verdict": design.get("verdict") if isinstance(design, dict) else None,
        "metrics": details.get("metrics") if isinstance(details, dict) else None,
        "render_loop": {k: loop.get(k) for k in
                        ("status", "stop_reason", "selected_subject", "workspace", "error")},
        "attempts": attempts,
        "rendered_spacing": loop.get("rendered_spacing"),
    })


if __name__ == "__main__":
    print(json.dumps(summarize(sys.argv[1]), indent=2))
