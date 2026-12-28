"""What did a change do to a report's meaning? Static comparison of two PBIR revisions.

`problems` are changes that make a report say something false or hide a signal: a red, amber or green
colour that is gone or unreadable, and a colour scale that contradicts the page's own text. `notes` are
changes to what is shown (fields, filters, sorting, units, pages, model): often intended, so only reported.
Theme colours are resolved with each report's own theme; colours that come from a measure are not seen.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path
from typing import Any

from vqs import colours as shown
from vqs.colours import signal as _signal
from vqs.restyle import _HEX6, _SHADE_TEXT, _page_names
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


def _colours(doc: dict[str, Any], theme: dict[str, Any], before: bool) -> dict[str, set[str]]:
    """Colours of one visual by role. An amber theme colour is not taken as a signal the old report gave."""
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
    for path, slot, percent in shown.walk_references(visual.get("objects")):
        role = (_RULE if "Conditional" in path and "Value" in path else
                _LINE if "ReferenceLine" in str(path[0]) else
                _KPI if card and path[0] in ("labels", "value") else None)
        colour = shown.shade(shown.slot_colour(slot, theme), percent)
        if role and not (before and _signal(colour) == "amber"):
            out[role].add(colour)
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


def _panels(doc: dict[str, Any], theme: dict[str, Any]) -> dict[str, str]:
    """Colours of the areas behind content: the page or visual background and table rows."""
    visual = doc.get("visual") if isinstance(doc.get("visual"), dict) else {}
    out = {}
    for holder, group, props in ((doc.get("objects"), "background", ("color",)),
                                 (visual.get("visualContainerObjects"), "background", ("color",)),
                                 (visual.get("objects"), "values", ("backColorPrimary", "backColorSecondary"))):
        found = shown._entry(holder, group)
        out.update({f"{group}.{p}": c for p in props if p in found and (c := shown.resolve(found[p], theme))})
    return out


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
    from vqs import check as sheets
    from vqs.reach import changed_formulas, reach

    before, after = _visuals(base), _visuals(head)
    names = {**_page_names(base), **_page_names(head)}
    problems, notes = [], []

    def add(target: list, rule: str, page: str | None, visual: str | None, text: str) -> None:
        where = " / ".join(x for x in (names.get(page, page), visual) if x)
        target.append({"rule": rule, "page": page, "visual": visual, "message": f"{where}: {text}" if where else text})

    def moved(was: list[str], now: list[str]) -> str:
        """What went and what came, in words; nothing when only the order or hidden settings changed."""
        gone, came = [x for x in was if x not in now], [x for x in now if x not in was]
        return f": {', '.join(gone) or 'none'} -> {', '.join(came) or 'none'}"[:400] if gone or came else ""

    themes = shown.tokens(base), shown.tokens(head)
    old, new = ({k: _colours(d, themes[i], i == 0) for k, d in docs.items()} for i, docs in enumerate((before, after)))
    readable, now_readable = shown.report_text(base), shown.report_text(head)
    hard_text: dict[tuple[str, str], list[tuple[float, float]]] = {}
    for place, pair in now_readable.items():
        ratio, was_ratio = contrast_ratio(*pair), contrast_ratio(*readable[place]) if place in readable else 0
        if ratio < 3.0 <= was_ratio and was_ratio > ratio * 1.2:  # 3:1 is enough for large text, which is not told apart
            hard_text.setdefault(place[:2], []).append((ratio, was_ratio))
    for (page, visual), found in sorted(hard_text.items()):
        add(problems, "text_unreadable", page, visual,
            f"text contrast fell from {min(found)[1]:.1f}:1 to {min(found)[0]:.1f}:1 on its background")
    turned_over = (shown.lightness(themes[0]["background"]) > 0.5) != (shown.lightness(themes[1]["background"]) > 0.5)
    papers = [{f.parent.name: d for f, d in shown.documents(r) if f.name == "page.json"} for r in (base, head)]
    for page, visual, was_doc, now_doc in (
            *((p, None, papers[0][p], papers[1][p]) for p in sorted(papers[0].keys() & papers[1].keys())),
            *((*k, before[k], after[k]) for k in sorted(before.keys() & after.keys()))):
        if turned_over and not visual and (hidden := shown.page_picture(now_doc)) is not None and hidden < 50 and (
                shown.picture_id(base, was_doc) == shown.picture_id(head, now_doc)):
            add(problems, "picture_not_adapted", page, None, "the page changed between light and dark, but the picture "
                "behind it did not: text on it may be unreadable. Replace it, or make it mostly see-through")
        panels, now_panels = _panels(was_doc, themes[0]), _panels(now_doc, themes[1])
        loud = sorted(p for p in panels.keys() & now_panels.keys()
                      if shown.is_neutral(panels[p]) and not shown.is_neutral(now_panels[p])
                      # a very dark navy or green is an ordinary dark-mode surface
                      and not (shown.is_neutral(now_panels[p], 0.25) and shown.lightness(now_panels[p]) < 0.25))
        if loud:
            add(problems, "background_became_colour", page, visual,
                f"{loud[0]} was {panels[loud[0]]}, now {now_panels[loud[0]]}")
    cards = sum("card" in str((d.get("visual") or {}).get("visualType", "")).casefold() for d in before.values())
    share = Counter(c for roles in old.values() for c in roles[_KPI])
    for key in sorted(before.keys() & after.keys()):
        page, visual = key
        for role, colours in old[key].items():
            if role == _KPI:  # a colour most KPIs share is styling, not a signal
                colours = {c for c in colours if share[c] * 2 < cards}
            was = {s for c in colours if (s := _signal(c))}
            now = {s for c in new[key][role] if (s := _signal(c))}
            lost = {s for s in was - now if not any(shown.same_hue(c, n) for c in colours if _signal(c) == s
                                                    for n in new[key][role])}
            if lost and (lost - {"amber"} or not now):
                add(problems, "status_colour_lost", page, visual,
                    f"{role} was {'/'.join(sorted(lost))} ({', '.join(sorted(colours))}), now "
                    + (", ".join(sorted(new[key][role])) or "without its own colour"))
        kept = {place: (slot, percent) for place, slot, percent in shown.measure_colours(before[key])}
        for place, slot, percent in shown.measure_colours(after[key]):
            was_colour = shown.shade(shown.slot_colour(kept[place][0], themes[0]), kept[place][1]) if place in kept else None
            now_colour = shown.shade(shown.slot_colour(slot, themes[1]), percent)
            if was_colour and _signal(was_colour) and _signal(was_colour) != _signal(now_colour):
                add(notes, "measure_colour_changed", page, visual,
                    f"a named measure was {_signal(was_colour)} ({was_colour}), now {now_colour}")
        if hard := _unreadable(after[key]) - _unreadable(before[key]):
            add(problems, "status_colour_unreadable", page, visual,
                f"conditional text {', '.join(sorted(hard))} is below 3:1 on the row colour")
        formats, now_formats = _number_format(before[key]), _number_format(after[key])
        if formats != now_formats:
            gone, came = ([x for x in a if x not in b] for a, b in ((formats, now_formats), (now_formats, formats)))
            add(notes, "number_format_changed", page, visual,
                f"units or decimals changed: {', '.join(gone) or 'automatic'} -> {', '.join(came) or 'automatic'}")
        ends, now_ends = shown.scales(before[key], themes[0]), shown.scales(after[key], themes[1])
        for place in ends.keys() & now_ends.keys():
            (low, high), (now_low, now_high) = ((e[place]["min"], e[place]["max"]) for e in (ends, now_ends))
            if shown.is_diverging(low, high) and not (
                    shown.same_hue(low, now_low) and shown.same_hue(high, now_high)):
                add(problems, "scale_colours_lost", page, visual,
                    f"the colour scale {low} to {high} is now {now_low} to {now_high}")
            elif shown.flattened(ends[place], now_ends[place]):
                add(problems, "scale_flattened", page, visual,
                    f"both ends of the colour scale look the same now ({now_low}, {now_high}); they were {low} and {high}")
        scales, now_scales = _scales(before[key]), _scales(after[key])
        if len(scales) == len(now_scales) and any(
                None not in (a, b) and a != b for a, b in zip(scales, now_scales)):
            words = _shade_words(after, page)
            if words and words == _shade_words(before, page):
                add(problems, "scale_contradicts_text", page, visual,
                    f"the colour scale is reversed but the page still says {'/'.join(sorted(words))!r}")
            else:
                # On a page that went from light to dark the light end is the one that stands out: same message.
                turned = (shown.lightness(themes[0]["background"]) > 0.5) != (shown.lightness(themes[1]["background"]) > 0.5)
                add(notes, "scale_turned_with_page" if turned else "scale_reversed", page, visual,
                    "the colour scale is reversed" + (", like the page background" if turned else ""))

    for label, here, there in (("removed", before, after), ("added", after, before)):
        for page, visual in sorted(here.keys() - there.keys()):
            add(notes, f"visual_{label}", page, visual, f"visual {label}")
    for key in sorted(before.keys() & after.keys()):
        said = [[t for t in (f["title"], f["below"], "" if f["fields"] else " ".join(f["text"].split())) if t] for f in map(sheets._facts, (before[key], after[key]))]
        if text := moved(*said):
            add(notes, "words_changed", *key, f"words changed{text}")
    was, now = _invariant_snapshot(base), _invariant_snapshot(head)
    for key in sorted(k for k in was.keys() | now.keys() if was.get(k) != now.get(k)):
        page, visual, *_, field = key.split("/")
        on_page = visual == "page"
        if field in _NOTES and (on_page or ((page, visual) in before and (page, visual) in after)):
            pair = (papers[0].get(page), papers[1].get(page)) if on_page else (before[page, visual], after[page, visual])
            facts = [] if on_page else [sheets._facts(d) for d in pair]
            text = (moved(*([sheets._named(x) for x in f["fields"]] for f in facts)) if field == "queryState" else
                    moved(*(f["sort"] or ["automatic"] for f in facts)) if field == "sortDefinition" else
                    moved(*([line.strip() for line in sheets._filter_lines(d, False)] for d in pair)) if _NOTES[field] == "filters" else "")
            add(notes, f"{_NOTES[field]}_changed", page, None if on_page else visual, f"{_NOTES[field]} changed{text}")
    reports = [_read_json(r / "definition" / "report.json") for r in (base, head)]
    if any(not isinstance(r, dict) for r in reports):
        raise ValueError("malformed report.json")
    if reports[0].get("filterConfig") != reports[1].get("filterConfig"):
        add(notes, "filters_changed", None, None, "report-level filters changed"
            + moved(*([line.strip() for line in sheets._filter_lines(r, False)] for r in reports)))
    formulas = []
    if found := reach(base, base_model, head, head_model):
        formulas = changed_formulas(found, head)
        why = [f"{len(formulas)} formula{'s' * (len(formulas) > 1)} ({', '.join(f['formula'] for f in formulas[:5])}{', ...' * (len(formulas) > 5)})"] if formulas else []
        why += [f"every page may show something else: {found['every']}"] if found["every"] else [] if formulas else ["nothing readers can see"]
        add(notes, "model_changed", None, None, f"{'semantic model files' if _model_digest(base_model) != _model_digest(head_model) else 'formulas written in the report'} changed: {'; '.join(why)}")
    return {"problems": problems, "notes": notes, "formulas": formulas}
