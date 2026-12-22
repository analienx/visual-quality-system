"""What did a change do to a report's meaning? Static comparison of two PBIR revisions.

`problems` are changes that make a report say something false or hide a signal: a red, amber or green
colour that is gone or unreadable, and a colour scale that contradicts the page's own text. `notes` are
changes to what is shown (fields, filters, sorting, units, pages, model): often intended, so only reported.
Only colours written in the visual files are seen; colours that come from the theme or a measure are not.
"""
from __future__ import annotations

import colorsys
import hashlib
from collections import Counter
from pathlib import Path
from typing import Any

from vqs.restyle import _HEX6, _SHADE_TEXT, _is_status, _page_names, _rgb
from vqs.theme import _invariant_snapshot, _read_json, contrast_ratio

_KPI, _LINE, _RULE = "KPI value", "reference line", "conditional colour"
_NOTES = {"queryState": "fields", "sortDefinition": "sorting", "filterConfig": "filters", "filters": "filters",
          "interactions": "interactions"}
_FORMAT = ("displayunits", "precision", "decimalplaces")
_MODEL_NOISE = {".pbi", ".platform", "diagramLayout.json"}


def _visuals(report: Path) -> dict[tuple[str, str], dict[str, Any]]:
    out = {}
    for file in sorted((report / "definition" / "pages").glob("*/visuals/*/visual.json")):
        doc = _read_json(file)
        if not isinstance(doc, dict) or not isinstance(doc.get("visual", {}), dict):
            raise ValueError(f"malformed visual.json: {file.parent.name}")  # noqa: TRY004 - callers block on ValueError
        out[(file.parents[2].name, file.parent.name)] = doc
    return out


def _leaves(node: Any, path: tuple = ()):
    if isinstance(node, dict):
        for key, child in node.items():
            yield from _leaves(child, (*path, key))
    elif isinstance(node, list):
        for i, child in enumerate(node):
            yield from _leaves(child, (*path, i))
    elif path:  # a visual without formatting has no leaves
        yield path, node


def _number_format(doc: dict[str, Any]) -> list[str]:
    """Display units and decimals written on one visual."""
    return sorted(f"{path[0]}.{key}={value}" for path, value in _leaves((doc.get("visual") or {}).get("objects"))
                  if (key := next((k for k in path if str(k).casefold().endswith(_FORMAT)), None)))


def _signal(color: str) -> str | None:
    if not _is_status(color):
        return None
    hue = colorsys.rgb_to_hls(*_rgb(color))[0] * 360
    return "green" if 90 <= hue <= 165 else "amber" if 15 < hue <= 50 else "red"


def _colours(doc: dict[str, Any]) -> dict[str, set[str]]:
    """Explicit colours of one visual by role; "theme" stands for a theme reference we cannot resolve."""
    visual = doc.get("visual") or {}
    card = "card" in str(visual.get("visualType", "")).casefold()
    out: dict[str, set[str]] = {_KPI: set(), _LINE: set(), _RULE: set()}
    for path, value in _leaves(visual.get("objects")):
        role = (_RULE if "Conditional" in path and "Value" in path else
                _LINE if "ReferenceLine" in str(path[0]) else
                _KPI if card and path[0] in ("labels", "value") else None)
        if role is None:
            continue
        text = str(value).strip("'").upper()
        if _HEX6.fullmatch(text):
            out[role].add(text)
        elif "ThemeDataColor" in path:
            out[role].add("theme")
    return out


def _scales(doc: dict[str, Any]) -> list[bool]:
    """True per colour scale whose high end is darker."""
    ends: dict[tuple, dict[str, str]] = {}
    for path, value in _leaves((doc.get("visual") or {}).get("objects")):
        text = str(value).strip("'").upper()
        for i, key in enumerate(path[:-1]):
            if key in ("linearGradient2", "linearGradient3") and path[i + 1] in ("min", "max") and _HEX6.fullmatch(text):
                ends.setdefault(path[:i], {})[path[i + 1]] = text
    pairs = [(contrast_ratio(e["min"], "#000000"), contrast_ratio(e["max"], "#000000"))
             for e in ends.values() if len(e) == 2]
    return [high < low if max(low, high) >= 1.5 * min(low, high) else None for low, high in pairs]


def _unreadable(doc: dict[str, Any]) -> set[str]:
    """Conditional text colours below 3:1 on the table's own explicit row colours (cells a rule paints are skipped)."""
    leaves = [(p, str(v).strip("'").upper()) for p, v in _leaves((doc.get("visual") or {}).get("objects"))]
    if any("backColor" in p and "Conditional" in p for p, _ in leaves):
        return set()
    rows = [v for p, v in leaves if ("backColorPrimary" in p or "backColorSecondary" in p) and _HEX6.fullmatch(v)]
    return {v for p, v in leaves if "fontColor" in p and "Conditional" in p and "Value" in p and _HEX6.fullmatch(v)
            and any(contrast_ratio(v, row) < 3.0 for row in rows)}


def _shade_words(visuals: dict[tuple[str, str], dict[str, Any]], page: str) -> Counter:
    return Counter(word.lower() for (p, _), doc in visuals.items() if p == page
                   for _, value in _leaves(doc) if isinstance(value, str) for word in _SHADE_TEXT.findall(value))


def _model_digest(model: str | Path | None) -> str | None:
    if model is None or not Path(model).is_dir():
        return None
    root, digest = Path(model), hashlib.sha256()
    for file in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = file.relative_to(root)
        if not _MODEL_NOISE & set(rel.parts):
            digest.update(rel.as_posix().encode() + b"\0" + file.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def compare(base: str | Path, head: str | Path, base_model: str | Path | None = None,
            head_model: str | Path | None = None) -> dict[str, list[dict[str, Any]]]:
    """{"problems": [...], "notes": [...]}; each entry has rule, page, visual, message."""
    base, head = Path(base), Path(head)
    before, after = _visuals(base), _visuals(head)
    names = {**_page_names(base), **_page_names(head)}
    problems, notes = [], []

    def add(target: list, rule: str, page: str | None, visual: str | None, text: str) -> None:
        where = " / ".join(x for x in (names.get(page, page), visual) if x)
        target.append({"rule": rule, "page": page, "visual": visual, "message": f"{where}: {text}" if where else text})

    old, new = ({k: _colours(d) for k, d in docs.items()} for docs in (before, after))
    cards = sum("card" in str((d.get("visual") or {}).get("visualType", "")).casefold() for d in before.values())
    share = Counter(c for roles in old.values() for c in roles[_KPI])
    for key in sorted(before.keys() & after.keys()):
        page, visual = key
        for role, colours in old[key].items():
            if role == _KPI:  # a colour most KPIs share is styling, not a signal
                colours = {c for c in colours if share[c] * 2 < cards}
            was = {s for c in colours if c != "theme" and (s := _signal(c))}
            now = {s for c in new[key][role] if c != "theme" and (s := _signal(c))}
            lost = was - now
            if lost and "theme" not in new[key][role] and (lost - {"amber"} or not now):
                add(problems, "status_colour_lost", page, visual,
                    f"{role} was {'/'.join(sorted(lost))} ({', '.join(sorted(colours - {'theme'}))}), now "
                    + (", ".join(sorted(new[key][role])) or "without its own colour"))
        if hard := _unreadable(after[key]) - _unreadable(before[key]):
            add(problems, "status_colour_unreadable", page, visual,
                f"conditional text {', '.join(sorted(hard))} is below 3:1 on the row colour")
        formats, now_formats = _number_format(before[key]), _number_format(after[key])
        if formats != now_formats:
            gone, came = ([x for x in a if x not in b] for a, b in ((formats, now_formats), (now_formats, formats)))
            add(notes, "number_format_changed", page, visual,
                f"units or decimals changed: {', '.join(gone) or 'automatic'} -> {', '.join(came) or 'automatic'}")
        scales, now_scales = _scales(before[key]), _scales(after[key])
        if len(scales) == len(now_scales) and any(
                None not in (a, b) and a != b for a, b in zip(scales, now_scales)):
            words = _shade_words(after, page)
            if words and words == _shade_words(before, page):
                add(problems, "scale_contradicts_text", page, visual,
                    f"the colour scale is reversed but the page still says {'/'.join(sorted(words))!r}")
            else:
                add(notes, "scale_reversed", page, visual, "the colour scale is reversed")

    for label, here, there in (("removed", before, after), ("added", after, before)):
        for page, visual in sorted(here.keys() - there.keys()):
            add(notes, f"visual_{label}", page, visual, f"visual {label}")
    was, now = _invariant_snapshot(base), _invariant_snapshot(head)
    for key in sorted(k for k in was.keys() | now.keys() if was.get(k) != now.get(k)):
        page, visual, *_, field = key.split("/")
        on_page = visual == "page"
        if field in _NOTES and (on_page or ((page, visual) in before and (page, visual) in after)):
            add(notes, f"{_NOTES[field]}_changed", page, None if on_page else visual, f"{_NOTES[field]} changed")
    reports = [_read_json(r / "definition" / "report.json") for r in (base, head)]
    if any(not isinstance(r, dict) for r in reports):
        raise ValueError("malformed report.json")
    if reports[0].get("filterConfig") != reports[1].get("filterConfig"):
        add(notes, "filters_changed", None, None, "report-level filters changed")
    if base_model and head_model and _model_digest(base_model) != _model_digest(head_model):
        add(notes, "model_changed", None, None, "semantic model files changed")
    return {"problems": problems, "notes": notes}
