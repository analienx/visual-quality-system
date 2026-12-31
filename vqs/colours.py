"""What colour does a report really show? Theme references resolved to hex, shared by restyle and the gate.

Real reports use theme colours for structure, not only for charts: a white panel can be "theme colour 8".
Everything here reads PBIR and theme JSON only; a theme a report does not carry falls back to Power BI's defaults.
"""
from __future__ import annotations

import colorsys
import copy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

# Power BI's default chart colours, for reports that name a built-in theme without including the file.
_DEFAULT_SERIES = ["#118DFF", "#12239E", "#E66C37", "#6B007B", "#E044A7", "#744EC2", "#D9B300", "#D64550"]
# (minimum, center, maximum) of the default themes, for colour scales that name no colours of their own.
_DEFAULT_SCALE = {"Fluent2": ("#FCE4D6", "#FAFAFA", "#D4EDFC"), "": ("#DEEFFF", "#D9B300", "#118DFF")}
_HEX = re.compile(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?")
_SEE_THROUGH = {"shape", "basicShape", "image", "actionButton", "group", "pageNavigator", "bookmarkNavigator"}
# Text that sits on the visual's own background: (group, text colour, colour behind it).
_LABELS = (("referenceLabelTitle", "titleFontColor", None), ("referenceLabelValue", "valueFontColor", None),
           ("referenceLabelDetail", "detailFontColor", None), ("cardTitle", "color", None),
           *((g, "dataLabelColor", None) for g in ("referenceLine", "y1AxisReferenceLine", "xAxisReferenceLine")),
           ("categoryAxis", "titleColor", None), ("valueAxis", "titleColor", None),
           ("header", "fontColor", "background"), ("items", "fontColor", "background"), ("date", "fontColor", "background"),
           ("categoryLabels", "categoryLabelFontColor", None), ("dataLabels", "dataLabelFontColor", None),
           ("levelHeader", "levelTitleFontColor", None), ("levelHeader", "levelSubtitleFontColor", None),
           ("keyInfluencersVisual", "primaryFontColor", "primaryColor"),
           ("keyInfluencersVisual", "secondaryFontColor", "secondaryColor"))
# Text that takes its colour from the theme when the report sets none: {kind of visual: (group, text colour, colour behind it)}.
_AXES = (("categoryAxis", "labelColor", None), ("valueAxis", "labelColor", None), ("legend", "labelColor", None))
_UNSET = {"slicer": (("header", "fontColor", "background"), ("items", "fontColor", "background")),
          "card": (("labels", "color", None), ("categoryLabels", "color", None)),
          "cardVisual": (("value", "fontColor", None), ("label", "fontColor", None)),
          "chart": (("title", "fontColor", "background"), *_AXES), "round": (("title", "fontColor", "background"), _AXES[2])}
_INHERITED = tuple(dict.fromkeys([*((g, p) for rows in _UNSET.values() for g, text, back in rows for p in (text, back) if p), ("labels", "color")]))
_QUIET = {"labelColor", "categoryLabels"}  # drawn in the theme's secondary text colour
_TABLE_GROUPS = {"columnHeaders": ("fontColor", "backColor"), "rowHeaders": ("fontColor", "backColor"),
                 "total": ("fontColor", "backColor"), "rowTotal": ("fontColor", "backColor"),
                 "columnTotal": ("fontColor", "backColor"), "subTotals": ("fontColor", "backColor")}


def rgb(color: str) -> tuple[float, float, float]:
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def to_hex(value: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, v)) * 255):02X}" for v in value)


def mix(color: str, other: str, amount: float) -> str:
    return to_hex(tuple(a + (b - a) * amount for a, b in zip(rgb(color), rgb(other))))


def _luminance(color: str) -> float:
    r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first: str, second: str) -> float:
    low, high = sorted((_luminance(first), _luminance(second)))
    return (high + 0.05) / (low + 0.05)


def readable_on(color: str, backgrounds: list[str], mode: str, minimum: float = 3.0) -> str:
    """`color`, or the same hue moved darker (light) / lighter (dark) until it is visible on every background."""
    step = -0.01 if mode == "light" else 0.01
    h, light, s = colorsys.rgb_to_hls(*rgb(color))
    while min(contrast(color, bg) for bg in backgrounds) < minimum and (light > 0.0 if step < 0 else light < 1.0):
        light = max(0.0, min(1.0, light + step))
        color = to_hex(colorsys.hls_to_rgb(h, light, s))
    return color


def lightness(color: str) -> float:
    """Perceived lightness, 0 to 1 (CIE L*)."""
    y = _luminance(color)
    return (116 * y ** (1 / 3) - 16) / 100 if y > 0.008856 else 9.033 * y


def is_neutral(color: str, tint: float = 0.16) -> bool:
    """White, grey, black or a barely tinted version of them: used for structure, not as a chart colour."""
    values = rgb(color)
    return max(values) - min(values) < tint


def is_status(color: str) -> bool:
    """A clearly red, amber or green colour: on a single KPI it usually means bad, warning or good."""
    r, g, b = rgb(color)
    hue, _, sat = colorsys.rgb_to_hls(r, g, b)
    degrees = hue * 360
    return sat > 0.4 and max(r, g, b) - min(r, g, b) > 0.25 and (
        degrees <= 50 or degrees >= 340 or 90 <= degrees <= 165)


def signal(color: str) -> str | None:
    if not is_status(color):
        return None
    hue = colorsys.rgb_to_hls(*rgb(color))[0] * 360
    return "green" if 90 <= hue <= 165 else "amber" if 15 < hue <= 50 else "red"


def same_hue(first: str, second: str) -> bool:
    """Same colour family, however pale or dark; grey only matches grey."""
    if is_neutral(first, 0.06) or is_neutral(second, 0.06):
        return is_neutral(first) and is_neutral(second)  # a dark theme's greys are slightly blue
    apart = abs(colorsys.rgb_to_hls(*rgb(first))[0] - colorsys.rgb_to_hls(*rgb(second))[0])
    return min(apart, 1 - apart) <= 1 / 9


def is_diverging(low: str, high: str) -> bool:
    """Two ends with different meanings (red to blue), or an end in a status colour; not a light-to-dark ramp."""
    if signal(low) != signal(high):  # gold to pale gold is a ramp, although only its strong end counts as amber
        return {signal(low), signal(high)} != {None, "amber"} or not same_hue(low, high)
    return not (is_neutral(low, 0.06) or is_neutral(high, 0.06) or same_hue(low, high))


def _load(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def custom_theme(report: Path) -> dict[str, Any]:
    """The report's own theme (registered file or a built-in one it carries); {} without one."""
    collection = _load(report / "definition" / "report.json").get("themeCollection")
    entry = collection.get("customTheme") if isinstance(collection, dict) else None
    name = entry.get("name") if isinstance(entry, dict) else None
    if not isinstance(name, str) or not name or Path(name).name != name:
        return {}
    resources = report / "StaticResources"
    return (_load(resources / "RegisteredResources" / name)
            or _load(resources / "SharedResources" / "BuiltInThemes" / f"{name.removesuffix('.json')}.json"))


def _base_file(report: Path) -> Path | None:
    """The base theme report.json names; the first one lying there when it names none of them."""
    collection = _load(report / "definition" / "report.json").get("themeCollection")
    entry = collection.get("baseTheme") if isinstance(collection, dict) else None
    name = str(entry.get("name")).removesuffix(".json") if isinstance(entry, dict) else None
    files = sorted((report / "StaticResources" / "SharedResources" / "BaseThemes").glob("*.json"))
    return next((f for f in files if f.stem == name), files[0] if files else None)


def base_theme(report: Path) -> dict[str, Any]:
    """The theme below the report's own one, if somebody made it; {} for one of Microsoft's."""
    file = _base_file(report)
    return {} if file is None or re.match(r"CY\d|Fluent2", file.name) else _load(file)


def tokens(report: str | Path) -> dict[str, Any]:
    """background, foreground, secondary text and chart colours in effect for a report."""
    report = Path(report)
    collection = _load(report / "definition" / "report.json").get("themeCollection")
    base = collection.get("baseTheme") if isinstance(collection, dict) else None
    name = str(base.get("name")) if isinstance(base, dict) else ""
    fluent, classic = name.startswith("Fluent2"), name.startswith("CY")
    out = {
        "fluent": fluent, "backgroundLight": "#C8C6C4" if fluent else "#F3F2F1", "backgroundNeutral": "#C8C6C4",
        "foregroundNeutralTertiary": "#B3B0AD", "secondaryBackground": "#F5F5F5", "shapeStroke": "#D1D1D1",
        **dict(zip(("minimum", "center", "maximum"), _DEFAULT_SCALE["Fluent2" if fluent else ""])),
        "background": "#FFFFFF", "foreground": "#252423", "foregroundNeutralSecondary": "#605E5C",
        "dataColors": list(_DEFAULT_SERIES), "styles": {}, "fills": {}, "margin": "#FFFFFF",
        # Microsoft's classic themes since 2019 draw the background of a text box, the newer ones do not.
        "panels": {} if classic and name[2:4] >= "19" else {"textbox": None},
        # How see-through a page colour is when the page does not say so: Microsoft's classic theme does not show it.
        "clear": 14.0 if fluent else 100.0 if classic else 0.0}
    file = _base_file(report)
    for doc in (_load(file) if file else {}, custom_theme(report)):
        for key in [k for k in out if k not in ("dataColors", "fluent", "panels", "styles", "margin", "clear")]:
            if isinstance(doc.get(key), str) and _HEX.fullmatch(doc[key]):
                out[key] = doc[key][:7].upper()
        series = doc.get("dataColors")
        if isinstance(series, list) and series and all(isinstance(c, str) and _HEX.fullmatch(c) for c in series):
            out["dataColors"] = [c[:7].upper() for c in series]
        for kind, entries in theme_groups(doc, "background"):
            if kind == "page" and (said := [e["transparency"] for e in entries if isinstance(e.get("transparency"), (int, float))]):
                out["clear"] = min(100.0, max(0.0, float(said[-1])))
    for doc in (base_theme(report), custom_theme(report)):
        for kind, entries in theme_groups(doc, "background"):
            if any(e.get("show") is False or _number(e.get("transparency")) >= 50 for e in entries):
                out["panels"][kind] = None  # not drawn
            elif colour := next((c for e in entries if (c := resolve(e.get("color"), out))), None):
                out["panels"][kind] = colour
            elif any(e.get("show") is True for e in entries) and out["panels"].get(kind, "") is None:
                del out["panels"][kind]  # switched on again above the base theme, in the general colour
        for kind, entries in theme_groups(doc, "fill"):
            defaults = [e for e in entries if e.get("$id") in (None, "default")]
            if any(e.get("show") is False or _number(e.get("transparency")) >= 50 for e in defaults):
                out["fills"][kind] = None  # fill switched off or transparent
            elif colour := next((c for e in defaults if (c := resolve(e.get("fillColor"), out))), None):
                out["fills"][kind] = colour
            elif any(e.get("show") is True for e in defaults) and out["fills"].get(kind, "") is None:
                del out["fills"][kind]
        for group, prop in _INHERITED:
            for kind, entries in theme_groups(doc, group):
                if colour := next((c for e in entries if e.get("$id") in (None, "default") and (c := resolve(e.get(prop), out))), None):
                    out["styles"][kind, group, prop] = colour
        for kind, entries in theme_groups(doc, "outspace"):  # what shines through a see-through page
            if kind == "page" and (colour := next((c for e in entries if (c := resolve(e.get("color"), out))), None)):
                out["margin"] = colour
    return out


def _number(value: Any) -> float:
    return value if isinstance(value, (int, float)) else 0.0


def theme_groups(theme: dict[str, Any], *names: str):
    """(visual type, entries) of these style groups in a theme file; "*" is every type. Wrong shapes are skipped."""
    styles = theme.get("visualStyles")
    for kind, presets in styles.items() if isinstance(styles, dict) else ():
        groups = presets.get("*") if isinstance(presets, dict) else None
        for name in names:
            if isinstance(groups, dict) and isinstance(found := groups.get(name), list):
                yield kind, [e for e in found if isinstance(e, dict)]


def shade(color: str, percent: Any) -> str:
    """Power BI's tint (towards white) or shade (towards black) of a theme colour."""
    if isinstance(percent, bool) or not isinstance(percent, (int, float)):
        return color
    return mix(color, "#FFFFFF" if percent > 0 else "#000000", min(abs(percent), 1.0))


def reference(node: Any) -> tuple[int, Any] | None:
    """(ColorId, Percent) of a theme reference."""
    ref = node.get("ThemeDataColor") if isinstance(node, dict) else None
    slot = ref.get("ColorId") if isinstance(ref, dict) else None
    return (slot, ref.get("Percent", 0)) if isinstance(slot, int) and not isinstance(slot, bool) and slot >= 0 else None


def slot_colour(slot: int, theme: dict[str, Any]) -> str:
    if slot < 2:  # always pure white and black in Power BI, whatever the theme's background and text colours are
        return "#FFFFFF" if slot == 0 else "#000000"
    return theme["dataColors"][(slot - 2) % len(theme["dataColors"])]


def resolve(node: Any, theme: dict[str, Any]) -> str | None:
    """Hex of a colour value: literal, theme reference, or None for a rule, a measure or a transparent colour."""
    while isinstance(node, dict) and "ThemeDataColor" not in node and "Literal" not in node:
        node = next((node[k] for k in ("solid", "color", "expr") if k in node), None)
    ref = reference(node)
    if ref:
        return shade(slot_colour(ref[0], theme), ref[1])
    value = node.get("Literal") if isinstance(node, dict) else node
    text = value.get("Value") if isinstance(value, dict) else value
    text = text.strip().strip("'") if isinstance(text, str) else ""
    if text != "dataColors" and isinstance(theme.get(text), str):
        return theme[text]  # a named theme colour, such as 'backgroundLight'
    return text[:7].upper() if _HEX.fullmatch(text) and not text.upper().endswith("00", 7) else None


def walk_references(node: Any, path: tuple = ()):
    """(path, slot, percent) of every theme reference under `node`; the path leads to the holding expression."""
    if isinstance(node, dict):
        ref = reference(node)
        if ref:
            yield path, *ref
            return
        for key, child in node.items():
            yield from walk_references(child, (*path, key))
    elif isinstance(node, list):
        for i, child in enumerate(node):
            yield from walk_references(child, (*path, i))


def documents(report: Path):
    """(file, document) of every page and visual."""
    pages = report / "definition" / "pages"
    for file in sorted([*pages.glob("*/page.json"), *pages.glob("*/visuals/*/visual.json")]):
        doc = _load(file)
        if doc:
            yield file, doc


def neutral_map(theme: dict[str, Any], palette: dict[str, Any]):
    """Moves a grey from the old background-to-text range onto the new one, so light and dark both keep the order."""
    if (theme["background"], theme["foreground"]) == (palette["surface"], palette["foreground"]):
        return lambda color: color  # already in these colours
    paper, ink = lightness(theme["background"]), lightness(theme["foreground"])
    span = (paper - ink) or 1.0

    def move(color: str) -> str:
        return mix(palette["surface"], palette["foreground"], max(0.0, min(1.0, (paper - lightness(color)) / span)))
    return move


def series_for(report: Path, palette: dict[str, Any], readable) -> list[str]:
    """New chart colours, slot by slot. Outside chart data, a white or grey slot is structure and stays neutral, and
    a red or green one keeps its meaning, as does a red, amber or green set for a named measure. Every other slot, and one only used for data, takes the palette in order."""
    theme, chosen = tokens(report), list(palette["dataColors"])
    move, used, status = neutral_map(theme, palette), set(), set()
    for _, doc in documents(report):
        used |= {slot - 2 for path, slot, _ in walk_references(doc) if slot >= 2 and "dataPoint" not in path}
        status |= {slot - 2 for _, slot, _ in measure_colours(doc) if slot >= 2 and signal(slot_colour(slot, theme))}
    out, free = [], 0
    for i in range(max([len(chosen), *(s + 1 for s in used | status if s < 1000)])):
        old = slot_colour(i + 2, theme)
        if i in used and is_neutral(old):
            out.append(move(old))
        elif i in status or (i in used and signal(old) in ("red", "green")):
            out.append(readable(old))
        else:
            out.append(chosen[free % len(chosen)])
            free += 1
    return out


def recolour_theme(node: Any, move, series: dict[str, str], readable) -> Any:
    """A theme's own style settings with new colours; sizes, fonts and switches stay."""
    if isinstance(node, dict):
        ref = reference(node.get("expr"))
        if ref and ref[0] < 2:
            return move(shade("#FFFFFF" if ref[0] == 0 else "#000000", ref[1]))
        return {k: recolour_theme(v, move, series, readable) for k, v in node.items()}
    if isinstance(node, list):
        return [recolour_theme(v, move, series, readable) for v in node]
    if isinstance(node, str) and _HEX.fullmatch(node):
        old, alpha = node[:7].upper(), node[7:]
        return (move(old) if is_neutral(old) else series.get(old) or readable(old)) + alpha
    return node


def merge_styles(base: Any, over: Any) -> Any:
    """`over` laid on `base`; style entries are matched by their $id."""
    if isinstance(base, dict) and isinstance(over, dict):
        return {**base, **{k: merge_styles(base[k], v) if k in base else v for k, v in over.items()}}
    if isinstance(base, list) and isinstance(over, list):
        out = copy.deepcopy(base)
        for entry in over:
            at = next((i for i, e in enumerate(out) if isinstance(e, dict) and e.get("$id") == entry.get("$id")), None)
            if at is None:
                out.append(entry)
            else:
                out[at] = merge_styles(out[at], entry)
        return out
    return over


def _placeholder(node: Any) -> str | None:
    literal = node.get("Literal") if isinstance(node, dict) else None
    value = literal.get("Value") if isinstance(literal, dict) else None
    return value.strip("'") if isinstance(value, str) else None


def names_a_measure(entry: Any) -> bool:
    """A chart colour set for one named measure ("Actual overspent"), not for a category value."""
    selector = entry.get("selector") if isinstance(entry, dict) else None
    return isinstance(selector, dict) and isinstance(selector.get("metadata"), str) and "data" not in selector


def measure_colours(doc: dict[str, Any]):
    """(path, slot, percent) of theme colours set for a named measure."""
    visual = doc.get("visual")
    objects = visual.get("objects") if isinstance(visual, dict) else None
    entries = objects.get("dataPoint") if isinstance(objects, dict) else None
    for i, entry in enumerate(entries if isinstance(entries, list) else []):
        if names_a_measure(entry):
            yield from walk_references(entry, ("visual", "objects", "dataPoint", i))


def scales(doc: dict[str, Any], theme: dict[str, Any]) -> dict[tuple, dict[str, str]]:
    """{path of a colour scale: {min, mid, max}} with resolved colours."""
    out: dict[tuple, dict[str, str]] = {}

    def walk(node: Any, path: tuple) -> None:
        if isinstance(node, dict):
            for kind in ("linearGradient2", "linearGradient3"):
                if isinstance(node.get(kind), dict):
                    stops = {}
                    for stop, own in (("min", "minimum"), ("mid", "center"), ("max", "maximum")):
                        if isinstance(node[kind].get(stop), dict):
                            value = node[kind][stop].get("color")
                            value = value.get("expr", value) if isinstance(value, dict) else value
                            # "minColor" and the like, or no colour at all: the theme's own scale.
                            unset = value is None or _placeholder(value) == f"{stop}Color"
                            stops[stop] = theme[own] if unset else resolve(value, theme)
                    stops = {k: v for k, v in stops.items() if v}
                    if {"min", "max"} <= stops.keys():
                        out[(*path, kind)] = stops
            for key, child in node.items():
                walk(child, (*path, key))
        elif isinstance(node, list):
            for i, child in enumerate(node):
                walk(child, (*path, i))

    visual = doc.get("visual")
    for root in ("objects", "visualContainerObjects"):
        walk(visual.get(root) if isinstance(visual, dict) else None, ("visual", root))
    return out


def flattened(before: dict[str, str], after: dict[str, str]) -> bool:
    """A colour scale whose two ends could be told apart and now look the same."""
    was, now = (contrast(s["min"], s["max"]) for s in (before, after))
    return was >= 1.6 and now < 1.4 and (same_hue(after["min"], after["max"]) or is_neutral(after["min"], 0.06)
                                         or is_neutral(after["max"], 0.06))


def painting_measures(node: Any, path: tuple = ()):
    """(name, is it behind text) of every measure or column whose value is used as a colour, not in a scale or a rule."""
    if isinstance(node, dict):
        if any(str(step).casefold().endswith("color") for step in path):
            for kind in ("Measure", "Aggregation", "Column"):
                if kind in node:
                    inner = node[kind] if isinstance(node[kind], dict) else {}
                    yield str(inner.get("Property") or "a field"), "dataPoint" not in path and any(
                        word in str(step).casefold() for step in path for word in ("background", "backcolor", "fill"))
                    return
        for key, child in node.items():
            if key not in ("FillRule", "Conditional"):
                yield from painting_measures(child, (*path, key))
    elif isinstance(node, list):
        for child in node:
            yield from painting_measures(child, path)


def measures_in(node: Any):
    """Names of all measures a visual uses, wherever."""
    if isinstance(node, dict):
        if isinstance(node.get("Measure"), dict) and isinstance(node["Measure"].get("Property"), str):
            yield node["Measure"]["Property"]
        for child in node.values():
            yield from measures_in(child)
    elif isinstance(node, list):
        for child in node:
            yield from measures_in(child)


# ---- which text sits on which background

def _entry(holder: Any, group: str) -> dict[str, Any]:
    """A group's properties in its normal state. Power BI keeps the on/off switch apart from the default state."""
    entries, out = holder.get(group) if isinstance(holder, dict) else None, {}
    for wanted in (None, {"id": "default"}):
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and entry.get("selector") == wanted and isinstance(entry.get("properties"), dict):
                out.update(entry["properties"])
    return out


def _literal(props: dict[str, Any], name: str) -> str | None:
    node = props.get(name)
    for key in ("expr", "Literal", "Value"):
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, str) else None


def _covers(props: dict[str, Any], default: bool, *names: str) -> bool:
    """Is this fill drawn, and solid enough to be the background of the text on it?"""
    show = _literal(props, "show")
    if not (default if show is None else show == "true"):
        return False
    value = next((v for n in names if (v := _literal(props, n))), "0").rstrip("DLdl")
    try:
        return float(value) < 50
    except ValueError:
        return True


def _box(doc: dict[str, Any], docs: dict[str, dict[str, Any]]) -> tuple[float, float, float, float, tuple[float, ...]] | None:
    """Left, top, width, height and the place in the stack: a group's own place counts before that of what is in it."""
    x = y = 0.0
    here, seen, z = doc, 0, ()
    own = doc.get("position")
    if not isinstance(own, dict):
        return None
    try:
        while isinstance(here, dict) and seen < 20:
            x, y = x + float(here["position"]["x"]), y + float(here["position"]["y"])
            z = (float(here["position"].get("z", 0)), *z)
            parent = here.get("parentGroupName")
            here, seen = docs.get(parent) if isinstance(parent, str) else None, seen + 1
        w, h = float(own["width"]), float(own["height"])
        if not all(math.isfinite(v) for v in (x, y, w, h, *z)):
            return None
        return x, y, w, h, z
    except (KeyError, TypeError, ValueError):
        return None


def _hidden(doc: Any, docs: dict[str, dict[str, Any]]) -> bool:
    """Hidden itself, or in a hidden group."""
    for _ in range(20):
        if not isinstance(doc, dict):
            return False
        if doc.get("isHidden") is True:
            return True
        doc = docs.get(doc.get("parentGroupName")) if isinstance(doc.get("parentGroupName"), str) else None
    return False


def _shared(a: tuple, b: tuple) -> float:
    """Area two boxes have in common."""
    return max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


def _blend_under(colour: str | None, props: dict[str, Any], under: str | None) -> str | None:
    if colour and 0 < (tr := _percent(props, "transparency")) < 100:
        return mix(colour, under, tr / 100) if under else None
    return colour


def _translucent_surface(doc: dict[str, Any], theme: dict[str, Any]) -> bool:
    """True when the drawn surface itself has 0 < transparency < 100 all the way down to `under`."""
    visual = doc.get("visual")
    if not isinstance(visual, dict):
        return True
    kind = str(visual.get("visualType", ""))
    if kind == "image":
        return False
    chrome, panels = _entry(visual.get("visualContainerObjects"), "background"), theme.get("panels", {})
    panel = panels[kind] if kind in panels else panels.get("*", theme["background"])
    has_bg = _covers(chrome, kind not in _SEE_THROUGH and panel is not None, "transparency")
    bg_trans = (not has_bg) or (0 < _percent(chrome, "transparency") < 100)
    if kind in ("shape", "basicShape", "actionButton"):
        is_line = kind in ("shape", "basicShape") and (
            _literal(_entry(visual.get("objects"), "shape"), "tileShape") == "'line'"
            or (kind == "basicShape" and _literal(_entry(visual.get("objects"), "general"), "shapeType") == "'line'"))
        if not is_line:
            fill = _entry(visual.get("objects"), "fill")
            fills = theme.get("fills", {})
            theme_fill = fills[kind] if kind in fills else fills.get("*")
            default_on = (theme_fill is not None) if (kind in fills or "*" in fills) else True
            fill_on = ("fillColor" in fill and _covers(fill, True, "transparency")) or (
                kind == "actionButton" and theme_fill is not None and _covers(fill, True, "transparency")) or (
                kind != "actionButton" and _covers(fill, default_on, "transparency") and bool(
                    theme_fill or theme.get("dataColors")))
            if fill_on:
                return 0 < _percent(fill, "transparency") < 100 and bg_trans
    return bg_trans


def _surface(doc: dict[str, Any], theme: dict[str, Any], under: str | None = None) -> tuple[bool, str | None]:
    """(something opaque is drawn, its colour or None when unknown) for one visual."""
    visual = doc.get("visual")
    if not isinstance(visual, dict):
        return False, None
    kind = str(visual.get("visualType", ""))
    if kind == "image":
        return True, None
    chrome, panels = _entry(visual.get("visualContainerObjects"), "background"), theme.get("panels", {})
    panel = panels[kind] if kind in panels else panels.get("*", theme["background"])
    has_bg = _covers(chrome, kind not in _SEE_THROUGH and panel is not None, "transparency")
    base = _blend_under(resolve(chrome["color"], theme) if "color" in chrome else panel or theme["background"],
                        chrome, under) if has_bg else under
    if kind in ("shape", "basicShape", "actionButton"):
        is_line = kind in ("shape", "basicShape") and (
            _literal(_entry(visual.get("objects"), "shape"), "tileShape") == "'line'"
            or (kind == "basicShape" and _literal(_entry(visual.get("objects"), "general"), "shapeType") == "'line'"))
        if not is_line:
            fill = _entry(visual.get("objects"), "fill")
            if "fillColor" in fill and _covers(fill, True, "transparency"):
                return True, _blend_under(resolve(fill["fillColor"], theme), fill, base)
            fills = theme.get("fills", {})
            has_theme_fill = kind in fills or "*" in fills
            theme_fill = fills[kind] if kind in fills else fills.get("*")
            if kind == "actionButton":
                if theme_fill is not None and _covers(fill, True, "transparency"):
                    return True, _blend_under(theme_fill, fill, base)
            else:
                default_on = (theme_fill is not None) if has_theme_fill else True
                if _covers(fill, default_on, "transparency"):
                    colour = theme_fill or (theme["dataColors"][0] if theme.get("dataColors") else None)
                    if colour:
                        return True, _blend_under(colour, fill, base)
    return (True, base) if has_bg else (False, None)


def page_fill(page: dict[str, Any]) -> Any:
    """The page's own background colour as it is written in the file, or None."""
    return _entry(page.get("objects"), "background").get("color")


def _percent(props: dict[str, Any], name: str) -> float:
    try:
        return min(100.0, max(0.0, float((_literal(props, name) or "0").rstrip("DLdl"))))
    except ValueError:
        return 0.0


def page_picture(page: dict[str, Any], group: str = "background") -> float | None:
    """How see-through (0 to 100) the picture behind a page is; None without one. Power BI also writes empty ones."""
    props = _entry(page.get("objects"), group)
    image = props.get("image")
    source = image.get("image") if isinstance(image, dict) else None
    if not isinstance(source, dict) or not source.get("url") or _literal(source, "url") == "''":
        return None
    return _percent(props, "transparency")


def picture_id(report: Path, page: dict[str, Any]) -> str | None:
    """What tells one page picture from another: its content, or its address when the file is not there."""
    if page_picture(page) is None:
        return None
    url = _entry(page["objects"], "background")["image"]["image"]["url"]
    name = next((v for path, v in _strings(url) if path[-1:] == ("ItemName",)), "")
    file = report / "StaticResources" / "RegisteredResources" / Path(name).name
    return hashlib.sha256(file.read_bytes()).hexdigest() if name and file.is_file() else json.dumps(url, sort_keys=True)


def _strings(node: Any, path: tuple = ()):
    for key, child in node.items() if isinstance(node, dict) else ():
        yield from [((*path, key), child)] if isinstance(child, str) else _strings(child, (*path, key))


def _clear(props: dict[str, Any], theme: dict[str, Any]) -> float:
    """How see-through the page colour is, in percent; the theme decides when the page does not."""
    return _percent(props, "transparency") if "transparency" in props else theme.get("clear", 0.0)


def _on_picture(page: dict[str, Any], theme: dict[str, Any]) -> bool:
    """Does the page show a picture: its own, or the one around it through a see-through page?"""
    if (own := page_picture(page)) is not None and own < 50:
        return True
    ground, around = _entry(page.get("objects"), "background"), page_picture(page, "outspace")
    return around is not None and around < 50 and (not ground or _clear(ground, theme) >= 50)


def _paper(page: dict[str, Any], theme: dict[str, Any]) -> str | None:
    """The page colour a reader sees: the margin colour (white by default) shines through a see-through background."""
    seen = theme.get("margin", "#FFFFFF")
    if _on_picture(page, theme):
        return None  # what the picture looks like is not known here
    for group in ("outspace", "background"):
        props = _entry(page.get("objects"), group)
        colour = resolve(props["color"], theme) if "color" in props else None
        if colour is None:
            if "color" in props:
                return None
            if group == "background":  # no colour chosen: known when page and margin look alike anyway
                return seen if abs(lightness(theme["background"]) - lightness(seen)) < 0.1 else None
            continue
        seen = mix(colour, seen, (_clear(props, theme) if group == "background" else _percent(props, "transparency")) / 100)
    return seen


def _unset(kind: str) -> tuple[tuple[str, str, str | None], ...]:
    """The text groups of a visual that are drawn in a theme colour when the report sets none."""
    if kind in _UNSET:
        return _UNSET[kind]
    return _UNSET["round"] if kind in ("pieChart", "donutChart") else _UNSET["chart"] if kind.endswith("Chart") else ()


def _bar_colour(visual: dict[str, Any], theme: dict[str, Any]) -> str | None:
    """The one colour of all bars of a chart, or None when they differ or a rule sets it."""
    state = visual["query"].get("queryState") if isinstance(visual.get("query"), dict) else None
    roles = {r: len(p) for r, s in state.items() if isinstance(s, dict) and isinstance(p := s.get("projections"), list)
             } if isinstance(state, dict) else {}
    if roles.get("Series") or roles.get("Y", 0) != 1 or roles.get("Y2"):
        return None
    objects = visual.get("objects")
    points = objects.get("dataPoint") if isinstance(objects, dict) else None
    fills = [e["properties"]["fill"] for e in points if isinstance(e, dict) and isinstance(e.get("properties"), dict)
             and "fill" in e["properties"]] if isinstance(points, list) else []
    if any(isinstance(e, dict) and e.get("selector") for e in points or [] if isinstance(points, list)):
        return None
    return resolve(fills[-1], theme) if fills else theme["dataColors"][0]


def surface_under(page: dict[str, Any], docs: dict[str, dict[str, Any]], name: str, theme: dict[str, Any],
                  unknown: bool = False, boxes: dict[str, Any] | None = None,
                  hidden: set[str] | None = None) -> tuple[bool, str | None, bool]:
    """(drawn, composited colour or None when unknown, sits on a picture) for one visual on a page."""
    doc = docs[name]
    paper = _paper(page, theme)
    boxes = boxes if boxes is not None else {n: _box(d, docs) for n, d in docs.items()}
    hidden = hidden if hidden is not None else {n for n, d in docs.items() if _hidden(d, docs)}
    box = boxes[name]
    under, under_pic = paper, unknown and _on_picture(page, theme)
    if box is not None and box[2] > 0 and box[3] > 0:
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        for _, other in sorted((b[4], n) for n, b in boxes.items() if b and n != name and b[4] < box[4]
                               and (n not in hidden or name in hidden)  # what is hidden together is shown together
                               and b[0] <= cx <= b[0] + b[2] and b[1] <= cy <= b[1] + b[3] and 2 * _shared(b, box)
                               >= box[2] * box[3]):  # a small button under the middle is not the background
            covered, colour = _surface(docs[other], theme, under=under)
            if covered:
                is_img = docs[other]["visual"].get("visualType") == "image"
                under, under_pic = colour, unknown and (is_img or (colour is None and under_pic and _translucent_surface(docs[other], theme)))
    drawn, behind = _surface(doc, theme, under=under)
    pictured = (not drawn or (behind is None and _translucent_surface(doc, theme))) and under_pic
    return drawn, (behind if drawn else under), pictured


def surface_bounds(page: dict[str, Any], docs: dict[str, dict[str, Any]], name: str, theme: dict[str, Any],
                   boxes: dict[str, Any] | None = None, hidden: set[str] | None = None) -> tuple[str, str] | None:
    """(darkest, brightest) possible rendered colours over an unknown image, or None when unconstrained."""
    paper = _paper(page, theme)
    boxes = boxes if boxes is not None else {n: _box(d, docs) for n, d in docs.items()}
    hidden = hidden if hidden is not None else {n for n, d in docs.items() if _hidden(d, docs)}
    box = boxes[name]
    low = high = paper if paper else None
    if low is None:
        low, high = "#000000", "#FFFFFF"
    chain = []
    if box is not None and box[2] > 0 and box[3] > 0:
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        chain = [docs[n] for _, n in sorted((b[4], n) for n, b in boxes.items() if b and n != name and b[4] < box[4]
                                            and (n not in hidden or name in hidden)
                                            and b[0] <= cx <= b[0] + b[2] and b[1] <= cy <= b[1] + b[3]
                                            and 2 * _shared(b, box) >= box[2] * box[3])]
    for layer in (*chain, docs[name]):
        ok_lo, next_lo = _surface(layer, theme, under=low)
        ok_hi, next_hi = _surface(layer, theme, under=high)
        if not ok_lo and not ok_hi:
            continue
        if next_lo is None or next_hi is None:
            low, high = "#000000", "#FFFFFF"
        else:
            low, high = next_lo, next_hi
    return None if {low, high} == {"#000000", "#FFFFFF"} else (low, high)


def page_text(page: dict[str, Any], docs: dict[str, dict[str, Any]], theme: dict[str, Any], unknown: bool = False,
              unset: bool = False):
    """(visual, path to the colour, text colour, background colour) where both are known and one was chosen by hand.
    With `unknown` also text on a picture; its background colour is None. With `unset` also text without a colour of
    its own; its path is where such a colour would go."""
    boxes, hidden = {name: _box(doc, docs) for name, doc in docs.items()}, {n for n, d in docs.items() if _hidden(d, docs)}
    for name, doc in docs.items():
        visual, box = doc.get("visual"), boxes[name]
        if not isinstance(visual, dict) or box is None:
            continue
        _, behind, pictured = surface_under(page, docs, name, theme, unknown=unknown, boxes=boxes, hidden=hidden)
        objects, chrome = visual.get("objects"), visual.get("visualContainerObjects")

        def pairs(holder: Any, root: str, group: str, text: str, back: str | None = None,
                  default: str = "foreground", back_group: str | None = None, name=name, visual=visual, behind=behind,
                  pictured=pictured):
            """One row per state or measure of a text group that has a colour of its own, or a fill behind it."""
            groups = holder if isinstance(holder, dict) else {}
            entries, fills = ([e if isinstance(e, dict) and isinstance(e.get("properties"), dict) else {"properties": {}}
                               for e in found] if isinstance(found := groups.get(g), list) else []
                              for g in (group, back_group or group))
            if back_group:  # a card's own fill can be switched off
                fills = [f for f in fills if _covers({**_entry(groups, back_group), **f["properties"]}, True, "transparency")]
            if any(_literal(e["properties"], "show") == "false" and not e.get("selector") for e in entries):
                return
            for i, entry in enumerate(entries):
                selector = entry.get("selector")
                if isinstance(selector, dict) and "scopeId" in str(selector.get("data")):  # one category's own label
                    continue
                own = next((f["properties"][back] for f in fills if back in f["properties"]
                            and f.get("selector") == selector), None)
                if text not in entry["properties"] and (own is None or back_group):
                    continue
                if own is None:
                    own = next((f["properties"][back] for f in fills if back in f["properties"]
                                and f.get("selector") in (None, {"id": "default"})), None)
                ink = resolve(entry["properties"][text], theme) if text in entry["properties"] else theme[default]
                ground = (resolve(own, theme) if own is not None else theme["styles"].get((visual.get("visualType"), group, back))
                          or theme["styles"].get(("*", group, back)) if back else None) or behind
                if ink and (ground or pictured and text in entry["properties"]):
                    yield name, ("visual", root, group, i, "properties", text), ink, ground

        def inherited(kind: str, group: str, text: str, back: str | None, name=name, visual=visual, behind=behind,
                      pictured=pictured):
            """The row of a text group whose colour comes from the theme."""
            root = "visualContainerObjects" if group == "title" else "objects"
            holder = visual.get(root)
            entries = holder.get(group, []) if isinstance(holder, dict) else []
            if not isinstance(entries, list) or any(isinstance(e, dict) and text in (e.get("properties") or {}) for e in entries):
                return
            own = _entry(holder, group)
            if _literal(own, "show") == "false":
                return
            styles, found = theme["styles"], [i for i, e in enumerate(entries) if isinstance(e, dict) and isinstance(
                e.get("properties"), dict) and e.get("selector") in ([{"id": "default"}] if kind == "cardVisual" and root == "objects"
                                                                     else (None, {"id": "default"}))]  # a new card ignores the others
            ink = styles.get((kind, group, text)) or styles.get(("*", group, text)) or theme[
                "foregroundNeutralSecondary" if (_QUIET & {group, text} or (group == "labels" and kind != "card")) else "foreground"]
            ground = (resolve(own[back], theme) if back in own else styles.get((kind, group, back))
                      or styles.get(("*", group, back))) if back else None
            if kind == "cardVisual" and root == "objects" and _covers(fill := _entry(holder, "fillCustom"), True, "transparency"):
                ground = resolve(fill.get("fillColor"), theme)
            if ground or behind or pictured:
                yield name, ("visual", root, group, found[-1] if found else len(entries), "properties", text), ink, ground or behind

        kind = str(visual.get("visualType", ""))
        rows = [*pairs(chrome, "visualContainerObjects", "title", "fontColor", "background"),
                *pairs(chrome, "visualContainerObjects", "subTitle", "fontColor")]
        if kind in ("tableEx", "pivotTable"):
            rows += [r for g, names in _TABLE_GROUPS.items() for r in pairs(objects, "objects", g, *names)]
            rows += [r for n in ("Primary", "Secondary")
                     for r in pairs(objects, "objects", "values", f"fontColor{n}", f"backColor{n}")]
        elif kind in ("shape", "basicShape", "actionButton", "pageNavigator", "bookmarkNavigator"):
            rows += pairs(objects, "objects", "text", "fontColor", "fillColor", "foreground", "fill")
        elif kind == "textbox":
            pass
        else:
            rows += [r for g in ("categoryAxis", "valueAxis", "legend") for r in pairs(objects, "objects", g, "labelColor")]
            rows += [r for g, p, back in _LABELS for r in pairs(objects, "objects", g, p, back)]
            if kind in ("lineChart", "areaChart", "stackedAreaChart"):  # elsewhere labels can sit inside a bar
                rows += pairs(objects, "objects", "labels", "color")
            elif kind.endswith(("barChart", "columnChart", "BarChart", "ColumnChart")):
                place = (_literal(_entry(objects, "labels"), "labelPosition") or "").strip("'")
                if place.startswith("Outside"):
                    rows += pairs(objects, "objects", "labels", "color")
                    if unset and _literal(_entry(objects, "labels"), "show") == "true":
                        rows += inherited(kind, "labels", "color", None)
                elif (place.startswith("Inside")
                      or (not place and kind.casefold().startswith(("stacked", "hundredpercentstacked")))) and (
                        bar := _bar_colour(visual, theme)):
                    rows += pairs(objects, "objects", "labels", "color", behind=bar, pictured=False)
                    if unset and _literal(_entry(objects, "labels"), "show") == "true":
                        rows += inherited(kind, "labels", "color", None, behind=bar, pictured=False)
            if kind == "gauge":
                rows += [r for g in ("labels", "calloutValue", "target") for r in pairs(objects, "objects", g, "color")]
            if "card" in kind.casefold():
                rows += [r for g, p in (("labels", "color"), ("categoryLabels", "color"), ("value", "fontColor"),
                                        ("label", "fontColor"))
                         for r in pairs(objects, "objects", g, p, "fillColor", back_group="fillCustom")]
        if "background" in _entry(chrome, "visualTooltip"):
            rows += [r for n in ("titleFontColor", "valueFontColor")
                     for r in pairs(chrome, "visualContainerObjects", "visualTooltip", n, "background")]
        if unset:
            rows += [r for g, text, back in _unset(kind) for r in inherited(kind, g, text, back)]
            title_props = _entry(chrome, "title")
            if ("title", "fontColor", "background") not in _unset(kind) and _literal(title_props, "show") == "true" and (
                    visual.get("query") or "text" in title_props):
                rows += inherited(kind, "title", "fontColor", "background")
        yield from rows
        if kind == "textbox" and (behind or pictured):
            general = objects.get("general") if isinstance(objects, dict) else None
            for i, entry in enumerate(general if isinstance(general, list) else []):
                paragraphs = ((entry.get("properties") or {}).get("paragraphs") if isinstance(entry, dict) else None) or []
                for j, paragraph in enumerate(paragraphs if isinstance(paragraphs, list) else []):
                    runs = paragraph.get("textRuns") if isinstance(paragraph, dict) else None
                    for k, run in enumerate(runs if isinstance(runs, list) else []):
                        style = run.get("textStyle", {}) if isinstance(run, dict) else None
                        if not isinstance(style, dict) or pictured and "color" not in style and not unset:
                            continue
                        ink = resolve(style["color"], theme) if "color" in style else theme["foreground"]
                        if ink:
                            yield name, ("visual", "objects", "general", i, "properties", "paragraphs", j, "textRuns", k,
                                         "textStyle", "color"), ink, behind


def text_on_pictures(report: Path, unset: bool = False) -> dict[tuple, str]:
    """{(page, visual, path): text colour} of the hand-coloured text on a page picture or on an image; with `unset`
    also of the text in the theme's colours."""
    theme, out = tokens(report), {}
    for folder in sorted((report / "definition" / "pages").glob("*")):
        docs = {f.parent.name: _load(f) for f in sorted(folder.glob("visuals/*/visual.json"))}
        for name, path, ink, ground in page_text(_load(folder / "page.json"), docs, theme, unknown=True, unset=unset):
            if ground is None:
                out[(folder.name, name, path)] = ink
    return out


def report_text(report: Path, unset: bool = False) -> dict[tuple, tuple[str, str]]:
    """{(page, visual, path): (text colour, background colour)} for a whole report."""
    theme, out = tokens(report), {}
    for folder in sorted((report / "definition" / "pages").glob("*")):
        docs = {f.parent.name: _load(f) for f in sorted(folder.glob("visuals/*/visual.json"))}
        for name, path, ink, ground in page_text(_load(folder / "page.json"), docs, theme, unset=unset):
            out[(folder.name, name, path)] = (ink, ground)
    return out
