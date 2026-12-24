"""House style: read the look of one good report so `restyle --style` and `gate --style` can follow it."""
from __future__ import annotations

import colorsys
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from vqs.pbix import accepts_pbix
from vqs.theme import (
    _CONTRAST_PAIRS,
    BUILTIN_PALETTES,
    ThemeError,
    _norm_hex,
    _registered_theme,
    _valid_hex,
    contrast_ratio,
    inventory,
    palette_contrast_check,
    relative_luminance,
    resolve_report_dir,
)

SCHEMA = "vqs.style/1"
_THEME_KEYS = {"foreground": "foreground", "accent": "tableAccent", "good": "good", "neutral": "neutral", "bad": "bad",
               "gradientMin": "minimum", "gradientCenter": "center", "gradientMax": "maximum"}
# Text drawn on a colour of its own: when it is unreadable there, plain ink replaces it.
_ON = {"accentForeground": "accent", "selectionForeground": "selection",
       "tableHeaderForeground": "tableHeader", "tooltipForeground": "tooltip"}
_FONTS = ("title", "header", "label", "callout")


def _used(report_dir: Path) -> tuple[dict[str, Counter], list[str]]:
    """Colours written in pages and visuals: {role: Counter}, and every colour seen."""
    roles: dict[str, Counter] = defaultdict(Counter)
    seen = set()
    for item in inventory(report_dir):
        colour = str(item.get("old")).strip("'")
        if item.get("kind") not in ("page", "visual") or not _valid_hex(colour):
            continue
        seen.add(_norm_hex(colour))
        if item.get("role"):
            roles[item["role"]][_norm_hex(colour)] += 1
    return roles, sorted(seen)


def _base_series(report_dir: Path) -> list[Any]:
    """Chart colours of the built-in theme the report uses when it has no custom one."""
    for path in sorted((report_dir / "StaticResources" / "SharedResources" / "BaseThemes").glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and isinstance(doc.get("dataColors"), list):
            return doc["dataColors"]
    return []


@accepts_pbix("report")
def learn(report: str | Path) -> dict[str, Any]:
    from vqs.restyle import _BLACK, _INK, _PAPER, _mix, _readable_on, brand_palette

    report_dir = resolve_report_dir(report)
    roles, seen = _used(report_dir)
    theme = _registered_theme(report_dir)[0] or {}
    if not theme and not roles:
        raise ThemeError("this report has no style of its own to learn: no custom theme and no colours set in its visuals")
    themed = {role: _norm_hex(theme[key]) for role, key in _THEME_KEYS.items() if _valid_hex(theme.get(key))}
    if _valid_hex(theme.get("background")):
        themed["canvas"] = _norm_hex(theme["background"])
        # Pages without a background of their own show the theme's.
        pages = len(list((report_dir / "definition" / "pages").glob("*/page.json")))
        roles["canvas"][themed["canvas"]] += max(0, pages - sum(roles["canvas"].values()))
    found = {**themed, **{role: c.most_common(1)[0][0] for role, c in roles.items() if role in BUILTIN_PALETTES[
        "executive-blue"]["light"] and role != "dataColors" and c}}
    series = [_norm_hex(c) for c in theme.get("dataColors") or _base_series(report_dir) if _valid_hex(c)][:12]

    canvas = found.get("canvas") or found.get("surface") or _PAPER
    surface = found.get("surface", canvas)
    mode = "dark" if relative_luminance(canvas) < 0.18 else "light"
    lead = found.get("accent") or (series[0] if series else None)
    if lead is None:
        raise ThemeError("this report has no chart colours of its own to learn")
    # Roles the report does not show follow from the ones it does, never from another palette's blue.
    palette = brand_palette(lead, mode)[0]
    # The most frequent text colour is often a grey label or white text on a banner: take the strongest regular one.
    total = sum(roles["foreground"].values())
    regular = [c for c, n in roles["foreground"].most_common() if n >= 0.15 * total]
    if "foreground" in themed:
        regular.append(themed["foreground"])
    ink = max(regular or [palette["foreground"]],
              key=lambda c: min(contrast_ratio(c, bg) for bg in (canvas, surface)))
    if regular and regular[0] != ink and min(contrast_ratio(regular[0], bg) for bg in (canvas, surface)) >= 4.5:
        found.setdefault("mutedForeground", regular[0])
    if regular:
        found["foreground"] = ink
    palette.update(
        canvas=canvas, surface=surface, surfaceElevated=surface, foreground=ink,
        mutedForeground=_mix(ink, surface, 0.25), subtleText=_mix(ink, surface, 0.25),
        outline=_mix(surface, ink, 0.15), gridline=_mix(surface, ink, 0.12), rowAlternate=_mix(surface, ink, 0.04),
        slicerBackground=surface, slicerForeground=ink, tableHeader=surface, tableHeaderForeground=ink,
        tooltip=ink, tooltipForeground=canvas)
    palette.update({"accent": lead, **found})
    if len(series) >= 8:
        palette["dataColors"] = series
    else:
        palette["dataColors"] = [*series, *(c for c in palette["dataColors"] if c not in series)][:8]
        while len(palette["dataColors"]) < 8:
            palette["dataColors"].append(_mix(series[len(palette["dataColors"]) % len(series)], ink, 0.3))
    palette["learned"] = True
    fonts = {k: v["fontFace"] for k in _FONTS if isinstance(v := (theme.get("textClasses") or {}).get(k), dict)
             and isinstance(v.get("fontFace"), str) and v["fontFace"].strip()}
    if fonts:
        palette["fonts"] = fonts

    adjusted = []
    for problem in palette_contrast_check(palette):
        role = problem["foreground"]
        old = palette[role]
        backgrounds = [palette[bg] for fg, bg, _, _ in _CONTRAST_PAIRS if fg == role]
        own = [c for c, _ in roles[role].most_common() if min(contrast_ratio(c, bg) for bg in backgrounds) >= 4.5]
        new = own[0] if own else old if role in _ON else _readable_on(old, backgrounds, mode, 4.5)
        if min(contrast_ratio(new, bg) for bg in backgrounds) < 4.5:
            new = max((_INK, _PAPER, _BLACK), key=lambda c: min(contrast_ratio(c, bg) for bg in backgrounds))
        palette[role] = new
        if role in found and new != old and role not in {a["role"] for a in adjusted}:
            adjusted.append({"role": role, "old": old, "new": new, "why": "too weak to read on its background"})
    left = palette_contrast_check(palette)
    if left:
        raise ThemeError("this report's backgrounds differ too much for one readable text colour: " + json.dumps(left[:2]))
    return {"schema": SCHEMA, "learnedFrom": report_dir.stem, "mode": mode,
            "learned": sorted([*found, *(["dataColors"] if series else []), *(["fonts"] if fonts else [])]),
            "adjusted": adjusted, "palette": palette,
            "colours": sorted({*seen, *(v for v in palette.values() if isinstance(v, str)), *palette["dataColors"]})}


@accepts_pbix("path")
def load_style(path: str | Path) -> dict[str, Any]:
    """A style file, checked because it may have been edited by hand; or a report to take the style from."""
    if Path(path).is_dir() or Path(path).suffix.casefold() == ".pbip":
        return learn(path)
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ThemeError(f"style file unreadable: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ThemeError(f"not a style file ({SCHEMA}); create one with: vqs learn REPORT --out style.json")
    palette, wanted = doc.get("palette"), BUILTIN_PALETTES["executive-blue"]["light"]
    series = palette.get("dataColors") if isinstance(palette, dict) else None
    fonts = palette.get("fonts", {}) if isinstance(palette, dict) else None
    if (doc.get("mode") not in ("light", "dark") or not isinstance(palette, dict)
            or set(palette) - {"fonts", "learned"} != set(wanted)
            or not all(_valid_hex(palette[r]) for r in wanted if r != "dataColors")
            or not isinstance(series, list) or len(series) < 8 or not all(_valid_hex(c) for c in series)
            or not isinstance(fonts, dict) or not all(k in _FONTS and isinstance(v, str) for k, v in fonts.items())
            or palette.get("learned", True) is not True
            or not isinstance(doc.get("colours"), list) or not all(_valid_hex(c) for c in doc["colours"])):
        raise ThemeError("style file is incomplete or malformed; create it again with vqs learn")
    return doc


def off_style(report: str | Path, style: dict[str, Any]) -> list[dict[str, Any]]:
    """Colours in the report's pages and visuals that are neither in the house style nor a shade of it.

    Red, amber and green are left alone: they usually say good or bad, not which house this is.
    """
    from vqs.restyle import _is_grey, _is_status, _rgb

    allowed = {_norm_hex(c) for c in style["colours"]} | {"#FFFFFF", "#000000"}
    hues = [colorsys.rgb_to_hls(*_rgb(c))[0] * 360 for c in allowed if not _is_grey(c)]

    def in_style(colour: str) -> bool:
        if colour in allowed or _is_status(colour):
            return True
        hue = colorsys.rgb_to_hls(*_rgb(colour))[0] * 360
        return not _is_grey(colour) and any(min(d := abs(hue - h), 360 - d) <= 6 for h in hues)

    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in inventory(resolve_report_dir(report)):
        colour = str(item.get("old")).strip("'")
        if item.get("kind") in ("page", "visual") and _valid_hex(colour) and not in_style(_norm_hex(colour)):
            key = (item["page"], item["visual"], _norm_hex(colour))
            out.setdefault(key, {"page": key[0], "visual": key[1] or None, "colour": key[2], "role": item.get("role")})
    return list(out.values())


def render_text(style: dict[str, Any], path: Path) -> str:
    p = style["palette"]
    lines = [f"House style of {style['learnedFrom']} ({style['mode']}): {path}",
             f"Page {p['canvas']}, cards {p['surface']}, text {p['foreground']}, accent {p['accent']}",
             "Chart colours: " + ", ".join(p["dataColors"][:8]),
             "Taken from the report: " + ", ".join(style["learned"]) + ". Everything else is derived from these."]
    lines += [f"Adjusted: {a['role']} {a['old']} -> {a['new']} ({a['why']})" for a in style["adjusted"]]
    lines += [f'Use it: vqs restyle OTHER --style "{path}"', f'Check with it: vqs gate OTHER --style "{path}"']
    return "\n".join(lines)
