"""One-command restyle: themed COPY of a report, validated against the original.

A thin orchestration over the theme engine (`load_palette`, `apply_theme`,
`audit_candidate`) and Microsoft validation. It writes only a new copy; the
original is digest-checked before and after. Nothing here grants acceptance:
the result still needs a look in Power BI Desktop.
"""
from __future__ import annotations

import colorsys
import json
import re
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from vqs.powerbi.author import mscli
from vqs.series_readability import MATRICES, categorical_series_findings, distance
from vqs.theme import (
    ThemeError,
    apply_theme,
    audit_candidate,
    contrast_ratio,
    load_palette,
    palette_contrast_check,
    resolve_report_dir,
    source_digest,
)

_HEX6 = re.compile(r"#[0-9A-Fa-f]{6}")
_INK, _PAPER, _BLACK = "#0B1220", "#FFFFFF", "#000000"
_DATA_CONTRAST = 3.0  # WCAG 1.4.11 non-text contrast for chart marks against the surface


def _rgb(color: str) -> tuple[float, float, float]:
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, v)) * 255):02X}" for v in rgb)


def _mix(color: str, other: str, amount: float) -> str:
    return _hex(tuple(a + (b - a) * amount for a, b in zip(_rgb(color), _rgb(other))))


def _hls(color: str, hue: float | None = None, light: float | None = None, sat: float | None = None) -> str:
    h, lightness, s = colorsys.rgb_to_hls(*_rgb(color))
    return _hex(colorsys.hls_to_rgb(h if hue is None else hue % 1.0,
                                    lightness if light is None else light, s if sat is None else sat))


def _readable_on(color: str, backgrounds: list[str], mode: str) -> str:
    """`color`, or the same hue moved darker (light) / lighter (dark) until 3:1 on every background."""
    step = -0.01 if mode == "light" else 0.01
    h, lightness, s = colorsys.rgb_to_hls(*_rgb(color))
    while min(contrast_ratio(color, bg) for bg in backgrounds) < _DATA_CONTRAST and 0.0 < lightness < 1.0:
        lightness = max(0.0, min(1.0, lightness + step))
        color = _hex(colorsys.hls_to_rgb(h, lightness, s))
    return color


def parse_brand(text: str) -> list[str]:
    """1-3 distinct #RRGGBB colours from a comma list, upper-cased; anything else is a ThemeError."""
    parts = [p.strip() for p in str(text).split(",")]
    if not 1 <= len(parts) <= 3:
        raise ThemeError(f"--brand takes 1 to 3 colours, got {len(parts)}")
    for part in parts:
        if not _HEX6.fullmatch(part):
            raise ThemeError(f"--brand colour {part!r} is not #RRGGBB (for example #0B5FFF)")
    colours = [p.upper() for p in parts]
    if len(set(colours)) != len(colours):
        raise ThemeError("--brand colours must be different from each other")
    return colours


def brand_palette(text: str, mode: str) -> tuple[dict[str, Any], list[dict[str, str]], list[str]]:
    """Complete palette from brand colours: (palette, adjusted [{brand, old, new}], notes)."""
    brand = parse_brand(text)
    palette = load_palette(mode, None, "executive-blue")
    backgrounds = [palette["surface"], palette["canvas"]]
    # Brand colours stay exact unless a chart mark in that colour would be hard to see on the surface.
    fitted = [_readable_on(c, backgrounds, mode) for c in brand]
    adjusted = [{"brand": f"brand {i + 1}", "old": old, "new": new}
                for i, (old, new) in enumerate(zip(brand, fitted)) if old != new]
    lead = fitted[0]
    palette.update(accent=lead, selection=lead, tableHeader=lead,
                   gradientCenter=lead,
                   gradientMin=_mix(lead, "#000000" if mode == "dark" else _PAPER, 0.5 if mode == "dark" else 0.85),
                   gradientMax=_mix(lead, _PAPER if mode == "dark" else "#000000", 0.7 if mode == "dark" else 0.45))
    for role, bg in (("accentForeground", "accent"), ("selectionForeground", "selection"),
                     ("tableHeaderForeground", "tableHeader")):
        # Black or white always reaches 4.5:1; the softer ink does not on some mid tones.
        palette[role] = next((c for c in sorted((_INK, _PAPER), key=lambda c: -contrast_ratio(c, palette[bg]))
                              if contrast_ratio(c, palette[bg]) >= 4.5), _BLACK)
    palette["dataColors"] = _fill_series(fitted, palette, mode)
    problems = palette_contrast_check(palette)
    if problems:
        raise ThemeError("brand palette fails contrast: " + json.dumps(problems))
    notes = [f"brand colours {a['series_indices'][0] + 1} and {a['series_indices'][1] + 1} are hard to tell "
             f"apart in a chart ({a['colors'][0]} / {a['colors'][1]})"
             for a in categorical_series_findings(palette["dataColors"])
             if max(a["series_indices"]) < len(fitted)]
    return palette, adjusted, notes


def _fill_series(chosen: list[str], palette: dict[str, Any], mode: str) -> list[str]:
    """Greedy farthest-point fill to 8 colours, scored on normal and colour-vision-deficient distance."""
    visions = ("normal", *MATRICES)
    lead_hue = colorsys.rgb_to_hls(*_rgb(chosen[0]))[0]
    lights, sats = ((0.24, 0.34, 0.44), (0.4, 0.8)) if mode == "light" else ((0.58, 0.68, 0.80), (0.75,))
    pool = [_hls("#808080", hue=lead_hue + k / 24, light=lt, sat=s) for k in range(24) for lt in lights for s in sats]
    backgrounds = [palette["surface"], palette["canvas"]]
    pool = [c for c in pool if min(contrast_ratio(c, bg) for bg in backgrounds) >= _DATA_CONTRAST]
    series = list(chosen)

    def score(color: str) -> float:
        return min(distance(color, other, v) * (1 if v == "normal" else 2.5)
                   for other in series for v in visions)

    while len(series) < 8:
        series.append(max((c for c in pool if c not in series), key=score))
    return series


def _codes(result: dict[str, Any]) -> Counter:
    full = (result.get("diagnostics_full") or {}).get("errors") or []
    return Counter(str(line).split(":", 1)[0] for line in full)


def compare_validation(source: dict[str, Any], copy: dict[str, Any]) -> dict[str, Any]:
    """Per-diagnostic-code error comparison; anything not run is 'not validated', never a pass."""
    ran = ("valid", "invalid")
    if source.get("status") not in ran or copy.get("status") not in ran:
        why = [f"{name}: {r.get('status')}" + (f" ({r['note']})" if r.get("note") else "")
               for name, r in (("original", source), ("copy", copy)) if r.get("status") not in ran]
        return {"state": "not_validated", "reason": "; ".join(why), "new_errors": []}
    before, after = _codes(source), _codes(copy)
    new = [{"code": code, "before": before.get(code, 0), "after": count}
           for code, count in sorted(after.items()) if count > before.get(code, 0)]
    # Diagnostics lists are capped, so the totals are compared as well.
    total_before, total_after = source.get("errorCount", 0), copy.get("errorCount", 0)
    if total_after > total_before and not new:
        new = [{"code": "(total)", "before": total_before, "after": total_after}]
    return {"state": "new_errors" if new else "ok", "new_errors": new,
            "original_errors": total_before, "copy_errors": total_after, "reason": None}


def _page_names(report_dir: Path) -> dict[str, str]:
    names = {}
    for page in (report_dir / "definition" / "pages").glob("*/page.json"):
        try:
            doc = json.loads(page.read_text(encoding="utf-8-sig"))
            names[page.parent.name] = str(doc.get("displayName") or page.parent.name)
        except (OSError, ValueError, AttributeError):
            names[page.parent.name] = page.parent.name
    return names


def _left_by_page(report_dir: Path, unresolved: list[dict[str, Any]]) -> dict[str, int]:
    names, left = _page_names(report_dir), Counter()
    for item in unresolved:
        parts = str(item.get("file", "")).replace("\\", "/").split("/")
        page = parts[parts.index("pages") + 1] if "pages" in parts[:-1] else None
        left[names.get(page, page) if page else "(report or theme level)"] += 1
    return dict(sorted(left.items()))


def restyle(report: str | Path, palette: dict[str, Any], mode: str, out: Path,
            label: str, validate=None, adjusted: list[dict[str, str]] | None = None,
            notes: list[str] | None = None) -> dict[str, Any]:
    """Apply `palette` to a copy under `out`; returns the result document (exit code in `exit`)."""
    report_dir = resolve_report_dir(report)
    before = source_digest(report_dir)
    manifest = apply_theme(report_dir, mode, palette, out)
    cand_report = Path(out) / manifest["candidateReport"]
    audit = audit_candidate(cand_report)
    validate = validate or mscli.validate
    check = compare_validation(validate(report_dir), validate(cand_report))
    unmodified = source_digest(report_dir) == before
    if check["new_errors"] or not unmodified or audit["integrityStatus"] != "pass":
        exit_code = 2
    else:
        exit_code = 0 if check["state"] == "ok" else 1
    wrapper = manifest.get("wrapper")
    left = audit["unresolved"]
    return {
        "schema": "vqs.restyle/1", "exit": exit_code, "palette": label, "mode": mode,
        "copy": str(out), "open": str(Path(out) / (wrapper or manifest["candidateReport"])),
        "coloursChanged": len(manifest["changes"]),
        "coloursLeft": len(left), "coloursLeftByPage": _left_by_page(cand_report, left),
        "adjusted": adjusted or [], "notes": notes or [],
        "integrity": audit["integrityStatus"], "validation": check,
        "originalUnmodified": unmodified,
        "originalUnmodifiedProof": "source digest equal before and after",
        "notAcceptance": "static result only; open the copy in Power BI Desktop and look at every page",
    }


def render_text(result: dict[str, Any]) -> str:
    check = result["validation"]
    lines = [f"Restyled copy ({result['palette']}, {result['mode']}): {result['copy']}",
             f"Open: {result['open']}",
             f"Colours changed: {result['coloursChanged']}"]
    left = result["coloursLeft"]
    lines.append(f"Custom colours left unchanged: {left}" + (
        " (" + ", ".join(f"{p}: {n}" for p, n in result["coloursLeftByPage"].items()) + ")" if left else ""))
    for item in result.get("adjusted") or []:
        lines.append(f"Brand colour adjusted for visibility on the {result['mode']} surface: "
                     f"{item['brand']} {item['old']} -> {item['new']}")
    lines += [f"Note: {n}" for n in result.get("notes") or []]
    if check["state"] == "ok":
        lines.append(f"Microsoft validation: no new errors (original {check['original_errors']}, "
                     f"copy {check['copy_errors']})")
    elif check["state"] == "new_errors":
        lines.append("Microsoft validation: NEW ERRORS in the copy: " + "; ".join(
            f"{e['code']} {e['before']} -> {e['after']}" for e in check["new_errors"]))
    else:
        lines.append(f"Microsoft validation: not validated ({check['reason']}). This is not a pass.")
    if result["integrity"] != "pass":
        lines.append(f"Integrity check: {result['integrity'].upper()}, discard this copy")
    lines.append("Original report: not modified" if result["originalUnmodified"]
                 else "Original report: CHANGED, discard this copy")
    lines.append("Not an approval: open the copy in Power BI Desktop and check every page.")
    return "\n".join(lines)


def default_out() -> Path:
    from vqs.cli import _private_run_root

    return _private_run_root() / f"restyle-{uuid.uuid4().hex[:12]}"


def cli(args) -> int:
    """Entry for `vqs restyle`; every refusal is `blocked: reason`, exit 2, no traceback."""
    try:
        out = args.out if args.out is not None else default_out()
        if args.page is not None and not args.gallery:
            raise ThemeError("--page only works with --gallery")
        if args.gallery:
            from vqs.restyle_gallery import write_gallery

            print(f"Gallery (layout sketch, not a Power BI render): {write_gallery(args.report, out, args.page)}")
            return 0
        if args.brand is not None:
            palette, adjusted, notes = brand_palette(args.brand, args.mode)
            label = "brand " + ",".join(parse_brand(args.brand))
        else:
            palette, adjusted, notes = load_palette(args.mode, None, args.palette or "executive-blue"), [], []
            label = args.palette or "executive-blue"
            if label != "executive-blue" and palette == load_palette(args.mode, None):
                notes = [f"{label} has no {args.mode} version, so this copy uses executive-blue {args.mode}"]
        result = restyle(args.report, palette, args.mode, out, label, adjusted=adjusted, notes=notes)
    except (ThemeError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"blocked: {exc}")
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False) if args.format == "json" else render_text(result))
    return result["exit"]
