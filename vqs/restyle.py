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
import shutil
import tempfile
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from vqs import colours
from vqs.colours import is_status as _is_status
from vqs.colours import mix as _mix
from vqs.colours import readable_on as _readable_on
from vqs.colours import rgb as _rgb
from vqs.colours import to_hex as _hex
from vqs.pbir import read_report_files
from vqs.pbix import is_pbix, pack, unpack
from vqs.powerbi.author import mscli
from vqs.series_readability import MATRICES, categorical_series_findings, distance
from vqs.theme import (
    THEME_SCHEMA,
    ThemeError,
    _inline_color,
    _read_json,
    _set_path,
    _update_report_json,
    apply_theme,
    audit_candidate,
    contrast_ratio,
    inventory,
    load_palette,
    palette_contrast_check,
    resolve_report_dir,
    source_digest,
)

_HEX6 = re.compile(r"#[0-9A-Fa-f]{6}")
_INK, _PAPER, _BLACK = "#0B1220", "#FFFFFF", "#000000"
_SHADE_TEXT = re.compile(r"\b(?:dark|light)(?:er|est)\b", re.IGNORECASE)
_MARKUP = re.compile(r"data:image/svg|<(?:svg|div|span|table|p|style)\b", re.IGNORECASE)
_AREAS = ("background", "backcolor", "fill", "grid", "border", "outline", "divider", "shade", "columnformatting")
_DECORATION = {"textbox", "shape", "basicShape", "image", "actionButton", "pageNavigator", "bookmarkNavigator"}
_TOUCHING = 4  # pixels
_DATA_CONTRAST = 3.0  # WCAG 1.4.11 non-text contrast for chart marks against the surface
_MARKER = 20  # pixels: a shape or background thinner than this is a strip or marker, not a panel
_FADED = 85  # percent: ordinary text stays above 4.5:1 even on a white picture
_LIGHT_PANEL = 0.65  # lightness above which a panel glares on a dark page


def _hls(color: str, hue: float | None = None, light: float | None = None, sat: float | None = None) -> str:
    h, lightness, s = colorsys.rgb_to_hls(*_rgb(color))
    return _hex(colorsys.hls_to_rgb(h if hue is None else hue % 1.0,
                                    lightness if light is None else light, s if sat is None else sat))


def parse_brand(text: str) -> list[str]:
    """1-3 distinct #RRGGBB colours from a comma list, upper-cased; anything else is a ThemeError."""
    parts = [p.strip() for p in str(text).split(",")]
    if not 1 <= len(parts) <= 3:
        raise ThemeError(f"--brand takes 1 to 3 colours, got {len(parts)}")
    for part in parts:
        if not _HEX6.fullmatch(part):
            raise ThemeError(f"--brand colour {part!r} is not #RRGGBB (for example #0B5FFF)")
    chosen = [p.upper() for p in parts]
    if len(set(chosen)) != len(chosen):
        raise ThemeError("--brand colours must be different from each other")
    return chosen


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
                   gradientCenter=_mix(lead, _PAPER, 0.35) if mode == "dark" else lead,
                   gradientMin=_readable_on(_mix(lead, _BLACK, 0.6), [palette["surface"]], mode) if mode == "dark"
                   else _mix(lead, _PAPER, 0.85),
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


def _is_grey(color: str) -> bool:
    return colorsys.rgb_to_hls(*_rgb(color))[2] < 0.35


def _keep_text_hierarchy(changes: list[dict[str, Any]], palette: dict[str, Any]) -> dict[tuple[str, str], tuple[str, str]]:
    """Grey text-box text that was clearly weaker than the page's strongest text stays the weaker colour."""
    pages: dict[str, dict[tuple[str, str], str]] = {}
    for c in changes:
        old = str(c["old"]).strip("'").upper()
        if "/textRuns/" in c["pointer"] and c.get("role") == "foreground" and _HEX6.fullmatch(old):
            pages.setdefault(c["file"].split("/")[2], {})[(c["file"], c["pointer"])] = old
    out = {}
    for runs in pages.values():
        # The source page is light when most of its text is readable on white.
        light = sum(contrast_ratio(v, _PAPER) >= 4.5 for v in runs.values()) * 2 >= len(runs)
        weight = {v: contrast_ratio(v, _PAPER if light else _BLACK) for v in runs.values()}
        top = max(weight.values())
        # Below 3:1 it was written for another background (a banner), so it says nothing about hierarchy.
        out.update({k: (v, palette["mutedForeground"]) for k, v in runs.items()
                    if _is_grey(v) and 3.0 <= weight[v] < 0.6 * top})
    return out


def _keep_scale_direction(cand_report: Path, changes: list[dict[str, Any]], palette: dict[str, Any],
                          names: dict[str, str]) -> tuple[dict[tuple[str, str], tuple[str, str]], list[str]]:
    """A page that says "darker = higher" must stay true; a scale reversed without such text is reported."""
    scales: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for c in changes:
        if "/linearGradient" in c["pointer"]:
            base, stop = re.split(r"/linearGradient[23]/", c["pointer"])
            scales.setdefault((c["file"], base), {})[stop.split("/")[0]] = c
    out, warnings = {}, []
    # The far end that is still visible on the new background, unless it is too close to the other end to tell apart.
    apart = [contrast_ratio(palette[k], _BLACK) for k in ("gradientMax", "gradientCenter")]
    strong = palette["gradientCenter" if max(apart) >= 1.5 * min(apart) else "gradientMin"]
    for (file, _), stops in sorted(scales.items()):
        if not {"min", "max"} <= stops.keys() or not all(
                _HEX6.fullmatch(str(c["old"]).strip("'")) for c in stops.values()):
            continue
        if colours.is_diverging(*(str(stops[s]["old"]).strip("'") for s in ("min", "max"))):
            continue  # its colours are kept
        (was_min, was_max), (now_min, now_max) = (
            [contrast_ratio(str(stops[s][key]).strip("'"), _BLACK) for s in ("min", "max")] for key in ("old", "new"))
        if max(was_min, was_max) < 1.5 * min(was_min, was_max) or (was_min < was_max) == (now_min < now_max):
            continue
        page = cand_report / "/".join(file.split("/")[:3])
        if any(_SHADE_TEXT.search(f.read_text(encoding="utf-8-sig")) for f in page.glob("visuals/*/visual.json")):
            ends = {"min": palette["gradientMax"], "mid": _mix(palette["gradientMax"], strong, 0.5), "max": strong}
            out.update({(file, c["pointer"]): (str(c["old"]).strip("'").upper(), ends[s]) for s, c in stops.items()})
        else:
            now = "lighter" if now_max > now_min else "darker"
            parts = file.split("/")
            warnings.append(f"{names.get(parts[2], parts[2])} / {parts[4]}: the colour scale is reversed, "
                            f"higher values are now {now}")
    return out, warnings


def _keep_meaning(cand_report: Path, changes: list[dict[str, Any]], palette: dict[str, Any],
                      mode: str) -> tuple[list[dict], list[str]]:
    """Text colours that carry meaning keep their hue, in a shade that is readable on the new background.

    KPI values that stand out in red/amber/green and reference lines in those colours (theming made them
    neutral), and conditional text colours (theming left them, so they may be unreadable now). Also keeps
    muted text muted and a described colour scale in its direction. Returns (edits, warnings). Text and cell
    coloured by two rules is only reported: which colour should give way is a design decision.
    """
    names = _page_names(cand_report)
    found = inventory(cand_report)
    kpis = {(c["file"], c["pointer"]): str(c["old"]).strip("'").upper() for c in changes
            if c.get("role") == "foreground" and "card" in str(c.get("visualType", "")).casefold()
            and c["pointer"].startswith(("/visual/objects/labels/", "/visual/objects/value/"))}
    share = Counter(kpis.values())
    cards = sum("card" in str((v.get("visual") or {}).get("visualType", "")).casefold()  # with or without a colour
                for v in read_report_files(cand_report)["visuals"].values())
    standout = {k: v for k, v in kpis.items() if _HEX6.fullmatch(v) and _is_status(v) and share[v] * 2 < cards}
    rules = [o for o in found if o["classification"] == "preserved" and o.get("visual")
             and "Conditional" in o["_path"] and _HEX6.fullmatch(str(o["old"]).strip("'"))]
    painted: dict[str, set[str]] = {}
    for o in rules:
        if "backColor" in o["_path"]:
            painted.setdefault(o["file"], set()).add(str(o["old"]).strip("'"))
    texts = [(o, standout[(o["file"], o["pointer"])]) for o in found if (o["file"], o["pointer"]) in standout]
    texts += [(o, str(o["old"]).strip("'").upper()) for o in rules
              if "fontColor" in o["_path"] and o["file"] not in painted]
    backgrounds = [palette["surface"], palette["rowAlternate"]]
    planned = [(o, old, _readable_on(old, backgrounds, mode, 4.5)) for o, old in texts]
    fixed, warnings = _keep_scale_direction(cand_report, changes, palette, names)
    fixed.update(_keep_text_hierarchy(changes, palette))
    for c in changes:
        old = str(c["old"]).strip("'").upper()
        if re.search(r"/(?:[xy]\d?AxisR|r)eferenceLine/", c["pointer"]) and _HEX6.fullmatch(old) and _is_status(old):
            fixed[(c["file"], c["pointer"])] = (
                old, _readable_on(old, backgrounds, mode, 4.5 if "/dataLabelColor/" in c["pointer"] else _DATA_CONTRAST))
    planned += [(o, *fixed[(o["file"], o["pointer"])]) for o in found if (o["file"], o["pointer"]) in fixed]
    edits, docs = [], {}
    for o, old, new in planned:
        if new != str(o["old"]).strip("'").upper():
            doc = docs.setdefault(o["file"], _read_json(cand_report / o["file"]))
            # Text-box runs hold a bare colour; every other literal is quoted.
            _set_path(doc, o["_path"], new if "textRuns" in o["_path"] else f"'{new}'")
            edits.append({"page": names.get(o["page"], o["page"]), "visual": o["visual"], "old": old, "new": new})
    for file, doc in docs.items():
        (cand_report / file).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for file in sorted(painted.keys() & {o["file"] for o in rules if "fontColor" in o["_path"]}):
        parts = file.split("/")
        warnings.append(f"{names.get(parts[2], parts[2])} / {parts[4]}: one rule paints cells and another colours "
                        "their text; check that the text is readable on every painted cell")
    return edits, warnings


def _keep_seamless(report_dir: Path, cand_report: Path, palette: dict[str, Any]) -> int:
    """Pages whose visuals had the page's colour and touch each other or its edge stay one area: a tinted page behind them
    would show them as ragged panels. Decided by at least half of the plain pages, so that all look alike. Returns how many."""
    theme, plain, touching = colours.tokens(report_dir), [], 0
    node: Any = colours.custom_theme(report_dir).get("visualStyles")
    for step in ("page", "*", "background", 0, "color"):  # the page colour of the report's own theme, if it has one
        node = node.get(step) if isinstance(node, dict) else node[0] if step == 0 and isinstance(node, list) and node else None
    usual = colours.resolve(node, theme) if node else None if theme["fluent"] else theme["background"]  # Fluent 2: grey
    for file in sorted((report_dir / "definition" / "pages").glob("*/page.json")):
        page, copy = _read_json(file), cand_report / file.relative_to(report_dir)
        if (page.get("objects") or {}).get("outspace") and "transparency" in json.dumps(page["objects"].get("background")):
            continue  # what shines through is another colour
        own = colours.page_fill(page)
        shown = colours.resolve(own, theme) if own else usual
        if shown is None or abs(colours.lightness(shown) - colours.lightness(theme["background"])) > 0.02:
            continue
        boxes, texts = [], []
        for visual in file.parent.glob("visuals/*/visual.json"):
            doc = _read_json(visual)
            at = doc.get("position")
            kind = str((doc.get("visual") or {}).get("visualType", ""))
            if kind and not doc.get("parentGroupName") and not doc.get("isHidden") and isinstance(
                    at, dict) and all(isinstance(at.get(k), (int, float)) for k in ("x", "y", "width", "height")):
                (texts if kind in _DECORATION else boxes).append(
                    (at["x"], at["y"], at["x"] + at["width"], at["y"] + at["height"]))
        boxes = boxes or texts  # text and pictures count only on a page without anything else
        size = [page.get("width"), page.get("height")]
        if not boxes or not all(isinstance(v, (int, float)) for v in size):
            continue
        plain.append(copy)
        touching += any(min(b[0], b[1], size[0] - b[2], size[1] - b[3]) < _TOUCHING for b in boxes) or any(
            max(a[0], b[0]) - min(a[2], b[2]) < _TOUCHING and max(a[1], b[1]) - min(a[3], b[3]) < _TOUCHING
            for i, a in enumerate(boxes) for b in boxes[:i])
    if not touching or touching * 2 < len(plain):
        return 0
    for copy in plain:
        doc = _read_json(copy)
        for path, colour in list(_leaf_colours(doc.get("objects") or {})):
            if path[0] in ("background", "outspace") and colour == str(palette["canvas"]).upper():
                _set_path(doc["objects"], list(path), f"'{palette['surface']}'")
        copy.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(plain)


def _fade_pictures(cand_report: Path, mode: str) -> list[str]:
    """A page that turns from light to dark (or back) keeps its picture, so the new text colours would vanish on it.
    The picture becomes a faint layer over the new page colour. Returns what to look at."""
    names, faded, margin = _page_names(cand_report), [], []
    for file in sorted((cand_report / "definition" / "pages").glob("*/page.json")):
        page = _read_json(file)
        hidden = colours.page_picture(page)
        if colours.page_picture(page, "outspace") is not None:  # it would shine through instead of the new colour
            margin.append(names.get(file.parent.name, file.parent.name))
            continue
        fade = hidden is not None and hidden < _FADED
        # The margin colour is what shines through a page; a see-through margin is white, whatever the theme says.
        before = json.dumps(page)
        for group, value in (("background", _FADED), ("outspace", 0))[not fade:]:
            entries = page.get("objects", {}).get(group)
            for entry in entries if isinstance(entries, list) else []:
                props = entry.get("properties") if isinstance(entry, dict) else None
                if isinstance(props, dict) and ("transparency" in props or "image" in props and group == "background"):
                    props["transparency"] = {"expr": {"Literal": {"Value": f"{value}D"}}}
        if json.dumps(page) != before:
            file.write_text(json.dumps(page, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if fade:
            faded.append(names.get(file.parent.name, file.parent.name))

    def listed(pages: list[str]) -> str:
        more = len(pages) - 3
        return ", ".join(pages[:3]) + (f" and {more} more page{'s' * (more > 1)}" if more > 0 else "")

    out = []
    if faded:
        out.append(f"{listed(faded)}: the page picture cannot be recoloured, so it is {_FADED}% see-through now; "
                   f"a version made for {mode} mode would look better")
    if margin:
        out.append(f"{listed(margin)}: the picture around the page was left as it is, also one on the page; "
                   f"check the text on them, or use pictures made for {mode} mode")
    return out


def _keep_readable(report_dir: Path, cand_report: Path, palette: dict[str, Any], mode: str) -> int:
    """Repair in the copy what a new palette breaks: colour scales with two meanings, tints of theme colours,
    data bars, and text that is harder to read on its own background than it was. Returns the number of repairs."""
    theme, now = colours.tokens(report_dir), colours.tokens(cand_report)
    move = colours.neutral_map(theme, palette)
    was_light = colours.lightness(theme["background"]) > 0.5
    flipped = was_light != (mode == "light")
    against_text = "dark" if mode == "light" else "light"  # a fill behind text moves away from the text colour
    ink, ground, docs, count = palette["foreground"], palette["surface"], {}, 0

    def put(file: Path, path: tuple, color: str, whole: bool = False) -> None:
        nonlocal count
        doc = docs.setdefault(file, _read_json(file))
        if path[0] == "visual" and path[4:5] == ("properties",):
            _make_room(doc["visual"], *path[1:4])
        holder = doc
        for step in path[:-1]:
            holder = holder.setdefault(step, {}) if step == "textStyle" else holder[step]
        literal = {"Literal": {"Value": f"'{color}'"}}
        value = color if "textRuns" in path else {"solid": {"color": {"expr": literal}}} if whole else literal
        if isinstance(holder.get(path[-1]), dict) and "expr" in holder[path[-1]]:  # keep the form Power BI wrote
            value = {"expr": literal}
        if holder.get(path[-1]) != value:
            holder[path[-1]] = value
            count += 1

    page_layers: dict[Path, tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, Any], set[str]]] = {}

    def _visual_surface(vfile: Path, vdoc: dict[str, Any]) -> str | None:
        if vfile.name != "visual.json" or vfile.parent.parent.name != "visuals":
            return colours._surface(vdoc, theme)[1]
        pdir = vfile.parent.parent.parent
        if pdir not in page_layers:
            pjson = pdir / "page.json"
            pdoc = _read_json(pjson) if pjson.is_file() else {}
            pdocs = {f.parent.name: _read_json(f) for f in sorted(pdir.glob("visuals/*/visual.json"))}
            pboxes = {n: colours._box(d, pdocs) for n, d in pdocs.items()}
            phidden = {n for n, d in pdocs.items() if colours._hidden(d, pdocs)}
            page_layers[pdir] = (pdoc, pdocs, pboxes, phidden)
        pdoc, pdocs, pboxes, phidden = page_layers[pdir]
        if vfile.parent.name not in pdocs:
            return colours._surface(vdoc, theme)[1]
        return colours.surface_under(pdoc, pdocs, vfile.parent.name, theme, boxes=pboxes, hidden=phidden)[1]

    for file, doc in colours.documents(report_dir):
        copy = cand_report / file.relative_to(report_dir)
        for path, slot, percent in colours.walk_references(doc):
            # A shade of a new colour can vanish into the background, unlike the old one: marks stay as visible, up to 3:1.
            area = "FillRule" in path or ("dataPoint" not in path and any(
                word in str(step).casefold() for step in path[2:] for word in _AREAS))
            need = 0 if area else min(_DATA_CONTRAST, contrast_ratio(
                colours.shade(colours.slot_colour(slot, theme), percent), theme["background"]))
            was = colours.shade(colours.slot_colour(slot, theme), percent)
            shown = colours.shade(colours.slot_colour(slot, now), percent)
            # A pale tint turns into a dark one below, and better than here (table stripes stay quiet).
            tinted = flipped and isinstance(percent, (int, float)) and percent > 0 and colours.lightness(
                colours.mix(colours.slot_colour(slot, now), ground, min(percent, 0.7))) <= _LIGHT_PANEL
            if mode != "light" and slot > 1 and not tinted and _is_panel(doc, path):
                if colours.lightness(shown) > _LIGHT_PANEL and (flipped or colours.lightness(was) <= _LIGHT_PANEL):
                    # The palette's slot can be a pastel or a yellow: a panel keeps only a dark tint of it.
                    put(copy, path, colours.mix(shown, ground, 0.75))
                    continue
                if flipped and isinstance(percent, (int, float)) and percent < 0:
                    continue  # already a dark shade: turning it towards the text would light the panel up
            if percent and colours.is_neutral(was) and any(step in ("background", "outspace") for step in path) and not (
                    colours.is_neutral(colours.shade(colours.slot_colour(slot, now), percent))):
                put(copy, path, move(was))  # a barely tinted background stays one, whatever the new chart colour is
                continue
            if mode != "light" and not flipped and slot == 0 and _is_panel(doc, path) and colours.lightness(shown) > _LIGHT_PANEL:
                put(copy, path, colours.mix(ground, ink, min(abs(percent) if isinstance(percent, (int, float)) else 0.0, 0.35)))
                continue
            if not flipped:
                if percent and contrast_ratio(shown, ground) < need - 0.05:
                    put(copy, path, _readable_on(shown, [ground], mode, need))
                continue
            if slot < 2 and _is_panel(doc, path) and (
                    colours.lightness(was) <= 0.35 if mode != "light" else colours.lightness(was) > _LIGHT_PANEL):
                continue  # a black panel in a light report suits dark mode as it is
            # Power BI tints towards white and shades towards black: keep the direction, towards the background or
            # the text. Its first two colours are fixed white and black: one was the background, the other the text.
            if (percent or slot < 2) and isinstance(percent, (int, float)) and "FillRule" not in path:
                own = _visual_surface(file, doc) if "dataPoint" in path else None
                was_ground = (slot == 0) == was_light and not (  # white text was never on a white page, nor a white
                    abs(percent) <= 0.2 and (_is_text(path)      # bar that stood out on its visual's own colour
                                             or bool(own) and contrast_ratio(was, own) >= _DATA_CONTRAST))
                base = colours.slot_colour(slot, now) if slot > 1 else ground if was_ground else ink
                to_ground = (percent > 0) == was_light if slot > 1 else not was_ground
                put(copy, path, _readable_on(colours.mix(base, ground if to_ground else ink, min(abs(percent), 0.7)),
                                             [ground], mode, need - 0.05))
        if flipped and mode != "light":
            for path, was in _leaf_colours(doc):
                if path[-2:] == ("Literal", "Value") and colours.lightness(was) <= 0.35 and colours.is_neutral(was) and _is_panel(doc, path):
                    put(copy, path[:-2], was)  # so does a nearly black panel; a blue one takes the brand colour
        elif mode != "light":
            current = docs.get(copy) or _read_json(copy)
            for path, val in _leaf_colours(current):
                if path[-2:] == ("Literal", "Value") and colours.lightness(val) > _LIGHT_PANEL and colours.is_neutral(val) and _is_panel(doc, path):
                    put(copy, path[:-2], ground)
        visual, bar = doc.get("visual"), now["dataColors"][0]
        objects = visual.get("objects", {}) if isinstance(visual, dict) and visual.get("visualType") == "funnel" else None
        if isinstance(objects, dict) and "dataPoint" not in objects and "'color'" not in str(objects.get("labels")) and (
                contrast_ratio(ink, bar) > contrast_ratio(ground, bar)):
            # Power BI writes the numbers in the bars in the background colour. The text colour also suits labels outside.
            label = {"properties": {"color": _inline_color(ink)}}
            if isinstance(old := objects.get("labels"), list) and old and isinstance(old[0], dict) and isinstance(
                    kept := old[0].get("properties", {}), dict):
                label = {**old[0], "properties": {**kept, **label["properties"]}}
            docs.setdefault(copy, _read_json(copy))["visual"].setdefault("objects", {})["labels"] = [
                label, *(old[1:] if isinstance(old, list) else [])]
            count += 1
        if isinstance(visual, dict) and visual.get("visualType") == "funnel":
            # The numbers keep the colour the report gave them: where the new theme changed it, the bars make room.
            shown_doc = docs.get(copy) or _read_json(copy)
            label, was_label = _funnel_label(shown_doc, now), _funnel_label(doc, theme)
            points, was_points = (_properties(d["visual"], "dataPoint") for d in (shown_doc, doc))
            if label and not points and contrast_ratio(label, bar) < min(4.5, contrast_ratio(was_label or label, theme["dataColors"][0])):
                put(copy, ("visual", "objects", "labels", 0, "properties", "color"),  # the bars have the theme's colour
                    max((ink, ground), key=lambda c: contrast_ratio(c, bar)), whole=True)
            for i, props in enumerate(points if label else []):
                fill = colours.resolve(props.get("fill"), now)
                was_fill = colours.resolve(was_points[i].get("fill"), theme) if i < len(was_points) else None
                if fill and contrast_ratio(label, fill) < (4.5 if label != was_label or not was_fill else min(
                        4.5, contrast_ratio(label, was_fill))):
                    away = "dark" if colours.lightness(label) < 0.5 else "light"
                    put(copy, ("visual", "objects", "dataPoint", i, "properties", "fill"),
                        _readable_on(fill, [label], away, 4.5), whole=True)
        ramps = colours.scales(_read_json(copy), now)
        for path, stops in colours.scales(doc, theme).items():
            on_a_map = any(str(step).endswith("Layer") for step in path)  # bubbles and areas are marks, not text fills
            behind_text = "dataPoint" not in path and not on_a_map and any(
                word in str(step).casefold() for step in path[2:] if step != "FillRule"
                for word in ("background", "backcolor", "fill"))
            if "dataPoint" in path and not colours.is_diverging(stops["min"], stops["max"]):
                # A light-to-dark ramp takes the palette's own ramp, but its faint end must stay as visible as it was,
                # and still fainter than the next step.
                new = ramps.get(path, {}).get("min")
                need = min(_DATA_CONTRAST, contrast_ratio(stops["min"], theme["background"]),
                           contrast_ratio(ramps[path].get("mid", ramps[path]["max"]), ground) / 1.3) if new else 0
                if new and contrast_ratio(new, ground) < need - 0.05:
                    put(copy, (*path, "min", "color"), _readable_on(new, [ground], mode, need))
                continue
            is_text = any("fontcolor" in str(step).casefold() or step == "labels" for step in path)
            for stop, old in stops.items():
                if colours.is_neutral(old, 0.06):
                    new = move(old)
                elif behind_text:  # never asked to be clearer than it was in the original
                    new = _readable_on(old, [ink], against_text, min(4.5, contrast_ratio(old, theme["foreground"])))
                else:
                    new = _readable_on(old, [ground], mode, 4.5 if is_text else min(
                        _DATA_CONTRAST, contrast_ratio(old, theme["background"])))
                put(copy, (*path, stop, "color"), new)
        for path, value in _leaf_colours(doc):
            if "Conditional" in path and "backColor" in path and path[-3:] == ("Value", "Literal", "Value"):
                put(copy, path[:-2], move(value) if colours.is_neutral(value, 0.06) else _readable_on(
                    value, [ink], against_text, 4.5))
            if "dataBars" in path and path[-3:] == ("expr", "Literal", "Value"):
                put(copy, path[:-2], move(value) if "axisColor" in path else _readable_on(value, [ink], against_text, 4.5))
    _save(docs)
    docs.clear()
    shades: dict[Path, bool] = {}
    page_layers: dict[Path, tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, Any], set[str]]] = {}

    def _visual_surface(vfile: Path, vdoc: dict[str, Any]) -> str | None:
        if vfile.name != "visual.json" or vfile.parent.parent.name != "visuals":
            return colours._surface(vdoc, theme)[1]
        pdir = vfile.parent.parent.parent
        if pdir not in page_layers:
            pjson = pdir / "page.json"
            pdoc = _read_json(pjson) if pjson.is_file() else {}
            pdocs = {f.parent.name: _read_json(f) for f in sorted(pdir.glob("visuals/*/visual.json"))}
            pboxes = {n: colours._box(d, pdocs) for n, d in pdocs.items()}
            phidden = {n for n, d in pdocs.items() if colours._hidden(d, pdocs)}
            page_layers[pdir] = (pdoc, pdocs, pboxes, phidden)
        pdoc, pdocs, pboxes, phidden = page_layers[pdir]
        if vfile.parent.name not in pdocs:
            return colours._surface(vdoc, theme)[1]
        return colours.surface_under(pdoc, pdocs, vfile.parent.name, theme, boxes=pboxes, hidden=phidden)[1]

    for file, doc in colours.documents(report_dir):
        copy = cand_report / file.relative_to(report_dir)
        changed = colours.scales(_read_json(copy), now)
        for path, stops in colours.scales(doc, theme).items():
            if path not in changed:
                continue
            page = file.parents[2] if file.name == "visual.json" else file.parent
            if page not in shades:
                shades[page] = any(_SHADE_TEXT.search(f.read_text(encoding="utf-8-sig")) for f in page.glob("visuals/*/visual.json"))
            told = shades[page]
            turned = told and not colours.is_diverging(stops["min"], stops["max"]) and (
                contrast_ratio(stops["min"], _BLACK) > contrast_ratio(stops["max"], _BLACK)) != (
                contrast_ratio(changed[path]["min"], _BLACK) > contrast_ratio(changed[path]["max"], _BLACK))
            if not turned and not colours.flattened(stops, changed[path]):
                continue
            if "dataPoint" in path:
                pale, strong = palette["gradientMin"], palette["gradientMax"]
            else:  # behind text: the strong end is as strong as the text allows, so the pale end gives way
                strong = max((changed[path][s] for s in ("min", "max")), key=lambda c: contrast_ratio(c, ground))
                pale = colours.mix(strong, ground, 0.8)
            if told:
                # "darker = higher" on the page stays true, also when the page itself turns light or dark.
                low_is_pale = (colours.lightness(stops["min"]) > colours.lightness(stops["max"])) == (
                    colours.lightness(pale) > colours.lightness(strong))
                if not low_is_pale and "dataPoint" not in path:
                    # The highest value must not fade into the table; without room for that the scale stays turned.
                    shown = (colours.mix(strong, ground, part / 10) for part in range(8, 0, -1))
                    pale = next((c for c in shown if contrast_ratio(c, strong) >= 1.4 and all(
                        contrast_ratio(c, palette[row]) >= 1.5 for row in ("surface", "rowAlternate"))), None)
                    if pale is None:
                        continue
            else:
                low_is_pale = contrast_ratio(stops["min"], theme["background"]) < contrast_ratio(
                    stops["max"], theme["background"])
            ends = {"min": pale if low_is_pale else strong, "mid": colours.mix(pale, strong, 0.5),
                    "max": strong if low_is_pale else pale}
            for stop in stops:
                put(copy, (*path, stop, "color"), ends[stop])
    _save(docs)
    docs.clear()
    page_layers: dict[Path, tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, Any], set[str]]] = {}

    def _visual_surface(vfile: Path, vdoc: dict[str, Any]) -> str | None:
        if vfile.name != "visual.json" or vfile.parent.parent.name != "visuals":
            return colours._surface(vdoc, theme)[1]
        pdir = vfile.parent.parent.parent
        if pdir not in page_layers:
            pjson = pdir / "page.json"
            pdoc = _read_json(pjson) if pjson.is_file() else {}
            pdocs = {f.parent.name: _read_json(f) for f in sorted(pdir.glob("visuals/*/visual.json"))}
            pboxes = {n: colours._box(d, pdocs) for n, d in pdocs.items()}
            phidden = {n for n, d in pdocs.items() if colours._hidden(d, pdocs)}
            page_layers[pdir] = (pdoc, pdocs, pboxes, phidden)
        pdoc, pdocs, pboxes, phidden = page_layers[pdir]
        if vfile.parent.name not in pdocs:
            return colours._surface(vdoc, theme)[1]
        return colours.surface_under(pdoc, pdocs, vfile.parent.name, theme, boxes=pboxes, hidden=phidden)[1]

    for file, doc in colours.documents(report_dir):
        for paths in _same_fills(doc).values():
            # Bars that shared a colour belong together. Some are named by a value and keep it, so the others do too.
            copy = cand_report / file.relative_to(report_dir)
            fills = [colours.resolve(_at(docs.get(copy) or _read_json(copy), path), now) for path, _ in paths]
            if len(set(fills)) > 1:
                kept = next((new for new, (_, old) in zip(fills, paths) if new == old), fills[0])
                for path, _ in paths:
                    put(copy, (*path, "expr"), kept)
    _save(docs)
    docs.clear()
    # Not the pages whose picture made room for the new colour.
    still = colours.text_on_pictures(cand_report, unset=True)
    for (page, visual, path), ink_before in colours.text_on_pictures(report_dir, unset=True).items():
        if still.get((page, visual, path), ink_before) != ink_before:  # the picture stays as it is, so the text on it does too
            put(cand_report / "definition" / "pages" / page / "visuals" / visual / "visual.json", path, ink_before, whole=True)
    _save(docs)
    docs.clear()
    before = colours.report_text(report_dir, unset=True)
    for key, (text, behind) in colours.report_text(cand_report, unset=True).items():
        if (ratio := contrast_ratio(text, behind)) >= 4.5 or (
                key in before and contrast_ratio(*before[key]) <= ratio
                and (contrast_ratio(*before[key]) >= 3.0 or (text, behind) == before[key])):
            continue
        hue = [] if colours.is_neutral(text) else [_readable_on(text, [behind], m, 4.5) for m in (mode, against_text)]
        new = next(c for c in (*hue, ink, ground, _PAPER, _BLACK) if contrast_ratio(c, behind) >= 4.5)
        page, visual, path = key
        put(cand_report / "definition" / "pages" / page / "visuals" / visual / "visual.json", path, new, whole=True)
    _save(docs)
    docs.clear()
    # Semi-transparent panels over images whose colour bounds still guarantee >= 4.5:1 regardless of image pixels.
    cand_layers: dict[str, tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, Any], set[str]]] = {}
    cand_bounds: dict[tuple[str, str], tuple[str, str] | None] = {}
    for (page, visual, path), text in colours.text_on_pictures(cand_report, unset=True).items():
        if (page, visual) not in cand_bounds:
            if page not in cand_layers:
                pdir = cand_report / "definition" / "pages" / page
                pdoc = _read_json(pdir / "page.json")
                pdocs = {f.parent.name: _read_json(f) for f in sorted(pdir.glob("visuals/*/visual.json"))}
                pboxes = {n: colours._box(d, pdocs) for n, d in pdocs.items()}
                phidden = {n for n, d in pdocs.items() if colours._hidden(d, pdocs)}
                cand_layers[page] = (pdoc, pdocs, pboxes, phidden)
            pdoc, pdocs, pboxes, phidden = cand_layers[page]
            cand_bounds[(page, visual)] = colours.surface_bounds(pdoc, pdocs, visual, now, boxes=pboxes, hidden=phidden) if visual in pdocs else None
        bounds = cand_bounds[(page, visual)]
        if bounds is None or min(contrast_ratio(text, bounds[0]), contrast_ratio(text, bounds[1])) >= 4.5:
            continue
        if (new := next((c for c in (ink, ground, _PAPER, _BLACK)
                         if min(contrast_ratio(c, bounds[0]), contrast_ratio(c, bounds[1])) >= 4.5), None)):
            put(cand_report / "definition" / "pages" / page / "visuals" / visual / "visual.json", path, new, whole=True)
    _save(docs)
    return count


def _make_room(visual: dict[str, Any], root: str, group: str, index: int) -> None:
    """The entry a text colour goes into, when the report had none because the theme set the colour."""
    entries = visual.setdefault(root, {}).setdefault(group, [])
    if index == len(entries):
        entries.append({"properties": {}, **({"selector": {"id": "default"}} if visual.get("visualType") == "cardVisual"
                                             and root == "objects" else {})})


def _properties(visual: dict[str, Any], group: str) -> list[dict[str, Any]]:
    """The property sets of one object group, an empty one for each wrongly shaped entry."""
    objects = visual.get("objects")
    entries = objects.get(group) if isinstance(objects, dict) else None
    return [props if isinstance(entry, dict) and isinstance(props := entry.get("properties"), dict) else {}
            for entry in entries] if isinstance(entries, list) else []


def _funnel_label(doc: dict[str, Any], theme: dict[str, Any]) -> str | None:
    """The colour a funnel's own settings give its numbers, else None."""
    return colours.resolve((_properties(doc["visual"], "labels") or [{}])[0].get("color"), theme)


def _is_text(path: tuple) -> bool:
    """A colour of words or numbers, such as fontColor, labelColor, or the plain color of data labels."""
    names = [step for step in path if isinstance(step, str)]
    if "properties" not in names[1:-1]:
        return False
    group, prop = names[(at := names.index("properties")) - 1], names[at + 1].casefold()
    return "fontcolor" in prop or prop.endswith(("labelcolor", "titlecolor", "textcolor")) or (
        prop == "color" and (group.casefold().endswith("labels") or group in ("cardTitle", "text", "calloutValue")))


def _is_panel(doc: dict[str, Any], path: tuple) -> bool:
    """A colour that fills an area others sit on: a background, or a shape or button. Thin strips and markers
    are accents, which stay bright."""
    names = [step for step in path if isinstance(step, str)]
    if "properties" not in names[1:-1] or "dataPoint" in names or "FillRule" in names:
        return False
    at = names.index("properties")
    group, prop = names[at - 1], names[at + 1]
    box = doc["position"] if isinstance(doc.get("position"), dict) else doc  # a page carries its size itself
    width, height = (v if isinstance(v := box.get(k), (int, float)) else 0 for k in ("width", "height"))
    panel_size = min(width, height) >= _MARKER or (min(width, height) >= 12 and width * height >= 4000)
    if (group in ("background", "outspace", "fillCustom") or prop.startswith("backColor")
            or (prop == "background" and group in ("items", "header", "visualTooltip"))):  # slicer parts, tooltips
        return panel_size or not (width and height)
    visual = doc.get("visual")
    return group == "fill" and isinstance(visual, dict) and visual.get("visualType") in (
        "shape", "basicShape", "actionButton") and panel_size


def _at(node: Any, path: tuple) -> Any:
    for step in path:
        node = node[step]
    return node


def _same_fills(doc: dict[str, Any]) -> dict[str, list[tuple[tuple, str]]]:
    """{colour: [(path, colour)]} of the data colours written more than once in one visual."""
    visual = doc.get("visual")
    objects = visual.get("objects") if isinstance(visual, dict) else None
    out: dict[str, list[tuple[tuple, str]]] = {}
    for path, colour in _leaf_colours(objects.get("dataPoint") if isinstance(objects, dict) else None):
        if path[1:] == ("properties", "fill", "solid", "color", "expr", "Literal", "Value"):
            out.setdefault(colour, []).append((("visual", "objects", "dataPoint", *path[:-3]), colour))
    return {colour: paths for colour, paths in out.items() if len(paths) > 1}


def _leaf_colours(node: Any, path: tuple = ()):
    if isinstance(node, (dict, list)):
        for key, child in node.items() if isinstance(node, dict) else enumerate(node):
            yield from _leaf_colours(child, (*path, key))
    elif isinstance(node, str) and _HEX6.fullmatch(node.strip("'")):
        yield path, node.strip("'").upper()


def _save(docs: dict[Path, Any]) -> None:
    for file, doc in docs.items():
        file.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def compare_validation(source: dict[str, Any], copy: dict[str, Any]) -> dict[str, Any]:
    """Per-diagnostic-code comparison; anything not run is 'not validated', never a pass."""
    why = [f"{name}: {reason}" for name, r in (("original", source), ("copy", copy))
           if (reason := mscli.not_checked(r))] or [r for r in [mscli.schema_gap(source, copy)] if r]
    if why:
        return {"state": "not_validated", "reason": "; ".join(why), "new_errors": [], "new_warnings": []}
    new: dict[str, list[dict[str, Any]]] = {"error": [], "warning": []}
    for row in mscli.introduced(source, copy, same_folder=False):
        new[row["severity"]].append({k: row[k] for k in ("code", "before", "after")})
    return {"state": "new_errors" if new["error"] else "new_warnings" if new["warning"] else "ok",
            "new_errors": new["error"], "new_warnings": new["warning"],
            "original_errors": source.get("errorCount", 0), "copy_errors": copy.get("errorCount", 0), "reason": None,
            "unpublished_schemas": copy.get("missingSchemas") or [], "themeUnchecked": mscli.theme_unchecked(copy)}


def _discount_own_theme(report_dir: Path, copy: dict[str, Any], check: dict[str, Any], validate) -> None:
    """Microsoft's validator skips a theme that is built in or misnamed, but reads the one VQS registers. What it
    then finds in the parts taken over from the report's own theme is old: register that theme unchanged in a
    scratch copy and count only what is new against it too."""
    own = colours.custom_theme(report_dir)
    if check["state"] not in ("new_errors", "new_warnings") or not own:
        return
    with tempfile.TemporaryDirectory(prefix="vqs-own-theme-") as scratch:
        twin = Path(scratch) / report_dir.name
        try:
            shutil.copytree(report_dir, twin)
        except OSError:
            return  # cannot tell old from new, so everything keeps counting as new
        target = twin / "StaticResources" / "RegisteredResources" / "VQSOwnTheme.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        # The validator checks a theme against Microsoft's schema only when it names one, as the theme of the copy does.
        target.write_text(json.dumps({**own, "$schema": THEME_SCHEMA, "name": target.name}, ensure_ascii=False),
                          encoding="utf-8")
        _update_report_json(twin, target.name, None)
        fair = compare_validation(validate(twin), copy)
    if fair["state"] == "not_validated":
        return
    for kind in ("new_errors", "new_warnings"):
        still = {row["code"] for row in fair[kind]}
        check["own_theme_problems"] = check.get("own_theme_problems", 0) + sum(
            row["after"] - row["before"] for row in check[kind] if row["code"] not in still)
        check[kind] = [row for row in check[kind] if row["code"] in still]
    check["state"] = "new_errors" if check["new_errors"] else "new_warnings" if check["new_warnings"] else "ok"


def _page_names(report_dir: Path) -> dict[str, str]:
    names = {}
    for page in (report_dir / "definition" / "pages").glob("*/page.json"):
        try:
            doc = json.loads(page.read_text(encoding="utf-8-sig"))
            names[page.parent.name] = str(doc.get("displayName") or page.parent.name)
        except (OSError, ValueError, AttributeError):
            names[page.parent.name] = page.parent.name
    return names


def _colours_in_formulas(report_dir: Path, cand_report: Path, palette: dict[str, Any], flipped: bool) -> list[str]:
    """Measures with colours of their own, named with the pages that use them. Where the formula can be read, only those
    that no longer suit: unreadable on the new background, or brand colours of the old look."""
    from vqs.check import formulas

    known, names = formulas(report_dir), _page_names(cand_report)

    def shades(name: str) -> set[str]:
        todo, seen = [name], set()
        while todo:
            if (one := todo.pop()) not in seen:
                seen.add(one)
                todo += [m for m in re.findall(r"\[([^\]]+)\]", known.get(one, "")) if m in known]
        return {h.upper() for one in seen for h in _HEX6.findall(known.get(one, ""))}

    paints: dict[tuple[str, tuple[str, ...]], Counter] = {}
    draws: dict[tuple[str, tuple[str, ...]], Counter] = {}
    for file, doc in colours.documents(cand_report):
        if file.name != "visual.json":
            continue
        for name, behind_text in set(colours.painting_measures(doc.get("visual"))):
            against, own = palette["foreground" if behind_text else "surface"], shades(name)
            bad = {c for c in own if (contrast_ratio(c, against) < 3 if flipped else not (colours.is_neutral(c) or _is_status(c)))}
            if bad or (flipped and not own):
                paints.setdefault((name, tuple(sorted(bad))), Counter())[file.parts[-4]] += 1
        for name in set(colours.measures_in(doc.get("visual"))):
            if _MARKUP.search(known.get(name, "")) and (own := shades(name)):
                draws.setdefault((name, tuple(sorted(own))), Counter())[file.parts[-4]] += 1

    def told(found: dict[tuple[str, tuple[str, ...]], Counter]) -> str:
        rows = []
        for (name, bad), pages in sorted(found.items(), key=lambda row: -row[1].total()):
            some = ", ".join(bad[:4]) + (f" and {len(bad) - 4} more" if len(bad) > 4 else "")
            rows.append(f"“{name}” ({some + '; ' if some else ''}{_places(pages, names)})")
        return "; ".join(rows[:8]) + (f"; and {len(rows) - 8} more" if len(rows) > 8 else "")

    return ([f"Formulas return colours: {told(paints)}"] if paints else []) + (
        [f"Formulas draw pictures (SVG or HTML) in fixed colours: {told(draws)}"] if draws else [])


def _places(pages: Counter, names: dict[str, str]) -> str:
    """“12 visuals on Overview, Sales and 3 more pages”"""
    first = [str(names.get(p, p)).strip() for p, _ in pages.most_common(2)]
    count, more = pages.total(), len(pages) - len(first)
    return f"{count} visual{'s' * (count > 1)} on " + (
        f"{', '.join(first)} and {more} more page{'s' * (more > 1)}" if more else " and ".join(first))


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
    text_edits, warnings = _keep_meaning(cand_report, manifest["changes"], palette, mode)
    _keep_seamless(report_dir, cand_report, palette)
    flipped = (colours.lightness(colours.tokens(report_dir)["background"]) > 0.5) != (mode == "light")
    pictures = _fade_pictures(cand_report, mode) if flipped else []
    warnings += pictures
    repaired = _keep_readable(report_dir, cand_report, palette, mode)
    fixed = _colours_in_formulas(report_dir, cand_report, palette, flipped)
    if flipped:
        warnings += [f"{text}. VQS never changes formulas: adapt them to {mode} mode yourself" for text in fixed]
    else:
        notes = [*(notes or []), *(f"{text}. They keep the old look: VQS never changes formulas" for text in fixed)]
    if source_digest(cand_report) != manifest["candidateDigest"]:  # whichever step above changed it; deliberate re-seal: the audit still checks this digest against the final copy
        manifest.update(candidateDigest=source_digest(cand_report), statusTextEdits=text_edits)
        (Path(out) / "theme-manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    from vqs.meaning import compare as compare_meaning

    warnings += [p["message"] for p in compare_meaning(report_dir, cand_report)["problems"]]
    audit = audit_candidate(cand_report)
    validate = validate or mscli.validate
    checked_copy = validate(cand_report)
    check = compare_validation(validate(report_dir), checked_copy)
    _discount_own_theme(report_dir, checked_copy, check, validate)
    unmodified = source_digest(report_dir) == before
    if check["state"] == "not_validated" or not unmodified or audit["integrityStatus"] != "pass":
        exit_code = 2  # not checked, or not to be trusted
    else:
        exit_code = 0 if check["state"] == "ok" else 1
    wrapper = manifest.get("wrapper")
    left = audit["unresolved"]
    return {
        "schema": "vqs.restyle/1", "exit": exit_code, "palette": label, "mode": mode,
        "copy": str(out), "open": str(Path(out) / (wrapper or manifest["candidateReport"])),
        "coloursChanged": len(manifest["changes"]),
        "coloursLeft": len(left), "coloursLeftByPage": _left_by_page(cand_report, left),
        "statusText": text_edits, "readabilityRepairs": repaired, "warnings": warnings,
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
    kept = [e for e in result["statusText"] if e["old"] != e["new"]]
    swaps = Counter((e["old"], e["new"]) for e in kept)
    for (old, new), count in swaps.most_common(5):
        rows = [e for e in kept if (e["old"], e["new"]) == (old, new)]
        where = f"{rows[0]['page']} / {rows[0]['visual']}" if count == 1 else _places(Counter(e["page"] for e in rows), {})
        lines.append(f"Meaning kept: {where} {old} -> {new}")
    if len(swaps) > 5:
        lines.append(f"Meaning kept: {len(swaps) - 5} more colours like these (--format json lists all)")
    if result["readabilityRepairs"]:
        lines.append(f"Kept readable or meaningful: {result['readabilityRepairs']} colours adjusted")
    same: dict[str, list[tuple[str, str]]] = {}
    for warning in result["warnings"]:
        place = re.match(r"(.+) / ([\w-]+): (.+)$", warning)
        same.setdefault(place[3] if place else warning, []).append((place[1], place[2]) if place else ("", ""))
    for text, places in same.items():
        where = f"{places[0][0]} / {places[0][1]}: " if len(places) == 1 and places[0][0] else (
            f"{_places(Counter(p for p, _ in places), {})}: " if places[0][0] else "")
        lines.append(f"CHECK in Desktop: {where}{text}" + (" (--format json lists all)" if len(places) > 1 else ""))
    for item in result.get("adjusted") or []:
        lines.append(f"Brand colour adjusted for visibility on the {result['mode']} surface: "
                     f"{item['brand']} {item['old']} -> {item['new']}")
    lines += [f"Note: {n}" for n in result.get("notes") or []]
    if check["state"] == "ok":
        lines.append(f"Microsoft validation: no new errors{' by VQS' if check.get('own_theme_problems') else ''} "
                     f"(original {check['original_errors']}, copy {check['copy_errors']})")
    elif check["state"] in ("new_errors", "new_warnings"):
        lines += [f"Microsoft validation: NEW {kind.upper()} in the copy: " + "; ".join(
            f"{e['code']} {e['before']} -> {e['after']}" for e in check[f"new_{kind}"])
            for kind in ("errors", "warnings") if check[f"new_{kind}"]]
    else:
        lines.append(f"Microsoft validation: not validated ({check['reason']}). This is not a pass.")
    if check.get("own_theme_problems"):
        lines.append(f"Note: the copy shows {check['own_theme_problems']} problems from the report's own theme, which "
                     "Microsoft's validator did not check in the original; VQS did not add them")
    if check.get("themeUnchecked"):
        lines.append(mscli.THEME_NOTE)
    if check.get("unpublished_schemas"):
        lines.append(mscli.SCHEMA_NOTE)
    if result["integrity"] != "pass":
        lines.append(f"Integrity check: {result['integrity'].upper()}, discard this copy")
    lines.append("Original report: not modified" if result["originalUnmodified"]
                 else "Original report: CHANGED, discard this copy")
    lines.append("Not an approval: open the copy in Power BI Desktop and check every page.")
    return "\n".join(lines)


def default_out() -> Path:
    from vqs.cli import _private_run_root

    return _private_run_root() / f"restyle-{uuid.uuid4().hex[:12]}"


def resolve_palette(palette: str | None = None, brand: str | None = None, mode: str | None = None,
                    style: str | Path | None = None) -> tuple[dict[str, Any], str, str, list, list[str]]:
    """(colours, mode, label, adjusted, notes) from plain options."""
    if sum(x is not None for x in (palette, brand, style)) > 1:
        raise ThemeError("choose one of: a palette, brand colours or a style file")
    if style is not None:
        from vqs.learn import load_style

        doc = load_style(style)
        if mode not in (None, doc["mode"]):
            raise ThemeError(f"this house style is {doc['mode']}; learn a {mode} one from a {mode} report")
        return doc["palette"], doc["mode"], f"house style of {doc.get('learnedFrom')}", [], []
    mode = mode or "light"
    if brand is not None:
        colours, adjusted, notes = brand_palette(brand, mode)
        label = "brand " + ",".join(parse_brand(brand))
    else:
        label = palette or "executive-blue"
        colours, adjusted, notes = load_palette(mode, None, label), [], []
        if label != "executive-blue" and colours == load_palette(mode, None):
            notes = [f"{label} has no {mode} version, so this copy uses executive-blue {mode}"]
    return colours, mode, label, adjusted, notes


def request(report: str | Path, *, palette: str | None = None, brand: str | None = None, mode: str | None = None,
            style: str | Path | None = None, out: Path | None = None) -> dict[str, Any]:
    """Restyle from plain options (CLI, MCP, fleet); raises ThemeError and friends when refused."""
    colours, mode, label, adjusted, notes = resolve_palette(palette, brand, mode, style)
    out = Path(out) if out is not None else default_out()
    if not is_pbix(report):
        there, ours = out.exists(), not out.exists() or not any(out.iterdir())
        try:
            return restyle(report, colours, mode, out, label, adjusted=adjusted, notes=notes)
        except Exception:
            if ours:
                shutil.rmtree(out, ignore_errors=True)  # a half-finished copy looks like a good one
                if there:
                    out.mkdir(exist_ok=True)  # the empty folder was the user's
            raise
    kind = Path(report).suffix.lower()
    if is_pbix(out) and out.suffix.lower() != kind:
        raise ThemeError(f"the new file must end in {kind}, like the original")
    target = out if is_pbix(out) else out / f"{Path(report).stem} {mode}{kind}"
    if target.exists():
        raise ThemeError(f"{target} already exists")
    with tempfile.TemporaryDirectory(prefix="vqs-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp).resolve()
        result = restyle(unpack(report, root / "original"), colours, mode, root / "copy", label,
                         adjusted=adjusted, notes=notes)
        if result["integrity"] == "pass":
            pack(report, resolve_report_dir(root / "copy"), target)
        else:
            target = "not written"
    return {**result, "copy": str(target), "open": str(target),
            "originalUnmodifiedProof": f"the {kind} was only read; its data model was copied byte for byte"}


def cli(args) -> int:
    """Entry for `vqs restyle`; every refusal is `blocked: reason`, exit 2, no traceback."""
    try:
        if args.page is not None and not args.gallery:
            raise ThemeError("--page only works with --gallery")
        if args.gallery:
            from vqs.restyle_gallery import write_gallery

            print(f"Gallery (layout sketch, not a Power BI render): {write_gallery(args.report, args.out or default_out(), args.page)}")
            return 0
        result = request(args.report, palette=args.palette, brand=args.brand, mode=args.mode,
                         style=args.style, out=args.out)
    except (ThemeError, OSError, ValueError, KeyError, TypeError) as exc:
        hint = ("; --out must be outside the report's project folder (or leave it out)"
                if "overlaps the original" in str(exc) else "")
        print(f"blocked: {exc}{hint}")
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False) if args.format == "json" else render_text(result))
    return result["exit"]
