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


def _frame_numbers(png):
    """Numbers only (size, divider, sampled colours); never pixels or images."""
    from vqs.visual import canvas as c

    width, height, channels, data = c._decode_png(png)
    raw = c._unfilter_scanlines(width, channels, data)
    seam = c._find_host_divider(raw, width, height, channels)
    xs = [int(width * f) for f in (0.05, 0.25, 0.5, 0.75, 0.95)]
    ys = [4, int(height * 0.1), int(height * 0.5), int(height * 0.9), height - 5]
    return {"size": [width, height], "channels": channels, "divider": list(seam),
            "samples": {f"{x},{y}": list(c._rgb_at(raw, width, channels, x, y)) for y in ys for x in xs}}


def _frames(run):
    out = {}
    for folder in ("baseline-renders-workspace", "render-1"):
        for png in [p for p in sorted((run / folder).glob("*.png")) if not p.name.startswith("canvas-")][:4]:
            try:
                out[f"{folder}/{png.stem[:24]}"] = _frame_numbers(png)
            except (OSError, ValueError, KeyError, IndexError) as exc:
                out[f"{folder}/{png.stem[:24]}"] = {"error": type(exc).__name__}
    return out


def _comparison(result):
    """Per-page pixel counts and the declared tolerances; no images."""
    if not isinstance(result, dict):
        return None
    keys = ("page", "status", "pixels_changed", "pixels_unexplained", "unexplained_box",
            "pixels_tolerated", "tolerated")
    return {"declared_margin_px": result.get("declared_margin_px"),
            "declared_tolerance": result.get("declared_tolerance"),
            "pages": [{k: p.get(k) for k in keys} for p in result.get("pages") or [] if isinstance(p, dict)]}


def summarize(root):
    root = Path(root)
    populate = _load(root / "populate.json")
    design = _load(root / "design.json")
    details = _load(root / "run" / "details.json")
    repair = details.get("spacing_repair", {}) if isinstance(details, dict) else {}
    loop = repair.get("render_loop") if isinstance(repair, dict) else None
    loop = loop if isinstance(loop, dict) else {}
    attempts = [{**{k: a.get(k) for k in ("decision", "desktop", "desktop_fallback", "error")},
                 "comparison": _comparison(a.get("comparison"))}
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
        "frames": _frames(root / "run"),
    })


if __name__ == "__main__":
    print(json.dumps(summarize(sys.argv[1]), indent=2))
