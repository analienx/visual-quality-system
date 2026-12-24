"""The web page's side of VQS (web/): the same engine as the command line, running inside the browser.

Everything returned is plain data for the page. Text from the report is untrusted: the page shows it as text.
"""
from __future__ import annotations

import functools
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from vqs import gate
from vqs.check import check, question
from vqs.meaning import _visuals
from vqs.pbix import unpack
from vqs.restyle import request, resolve_palette
from vqs.restyle_gallery import _svg, pick_page
from vqs.theme import palette_presets
from vqs.xray import _visual_title

_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError)


@functools.lru_cache(maxsize=2)
def _unpacked(pbix: str) -> tuple[Path, tempfile.TemporaryDirectory]:
    """The report of a chosen file, unpacked once: its data model can be large. The folder goes when the entry does."""
    holder = tempfile.TemporaryDirectory(prefix="vqs-", ignore_cleanup_errors=True)
    return unpack(pbix, Path(holder.name).resolve()), holder


def _pages(report: Path) -> list[str]:
    """Names of the pages that can be sketched, the fullest first."""
    first, names = pick_page(report, None)["name"], []
    for file in sorted((report / "definition" / "pages").glob("*/page.json")):
        try:
            names.append(pick_page(report, file.parent.name)["name"])
        except _ERRORS:
            continue
    return [first, *(n for n in dict.fromkeys(names) if n != first)]


def open_report(pbix: str) -> dict[str, Any]:
    """What the page needs after a file was chosen: findings, page names and palettes."""
    try:
        report = _unpacked(pbix)[0]
        pages, found = _pages(report), check(report)
    except _ERRORS as exc:
        return {"error": str(exc)}
    if found["verdict"] == "blocked":
        return {"error": found["reason"]}
    looks = []
    for name in palette_presets():
        for mode in ("light", "dark"):
            colours, _, _, _, notes = resolve_palette(palette=name, mode=mode)
            if not notes:  # some palettes exist in one mode only
                looks.append({"palette": name, "mode": mode, "colours": [colours["canvas"], *colours["dataColors"][:4]]})
    return {"name": Path(pbix).name, "pages": pages, "findings": found["findings"], "note": found["note"], "looks": looks,
            "question": question(report, limit=60_000)}


def sketch(pbix: str, page: str, options: dict[str, Any]) -> dict[str, Any]:
    """The report's own layout in the chosen colours, as an SVG; it has no data and is not a Power BI picture."""
    try:
        colours, mode, _, adjusted, notes = resolve_palette(**options)
        svg = _svg(pick_page(_unpacked(pbix)[0], page), colours)
    except _ERRORS as exc:
        return {"error": str(exc)}
    return {"svg": svg, "mode": mode, "notes": [
        *notes, *(f"{a['old']} is hard to see on a {mode} page, so {a['new']} is used instead" for a in adjusted)]}


def _look_at(result: dict[str, Any], pbix: str) -> list[str]:
    """The restyle warnings with chart titles instead of ids, one line per kind."""
    titles = {visual: _visual_title(doc) for (_, visual), doc in _visuals(_unpacked(pbix)[0]).items()}
    places: dict[str, list[str]] = defaultdict(list)
    for text in result["warnings"]:
        if match := re.fullmatch(r"(.+?) / ([^\s:/]+): (.+)", text, re.DOTALL):
            title = titles.get(match[2])
            places[match[3]].append(match[1] + (f" (“{title[:60]}”)" if title else ""))
        else:
            places[text].append("")
    lines = []
    for text, where in places.items():
        named = [w for w in dict.fromkeys(where) if w]
        if "colour scale is reversed" in text:
            text = "the highest values now have the lightest colour. Check that a text like “darker = higher” is still true"
        lines.append(f"{', '.join(named[:4])}{f' and {len(named) - 4} more' if len(named) > 4 else ''}: {text}" if named else text)
    if result["coloursLeft"]:
        where = ", ".join(list(result["coloursLeftByPage"])[:4])
        lines.append(f"{where}: {result['coloursLeft']} special colours stay as they were, because VQS could not tell what they are for")
    return lines


def make(pbix: str, target: str, options: dict[str, Any]) -> dict[str, Any]:
    """Write the restyled .pbix and compare it with the original; `ok` is true only when the comparison passed."""
    try:
        Path(target).unlink(missing_ok=True)
        result = request(pbix, out=Path(target), **options)
        if result["open"] == "not written":
            return {"error": "the new file did not pass its own integrity check, so it was not written"}
        verdict = gate.run(target, baseline=Path(pbix), style_only=True)
        if verdict["verdict"] == "blocked":
            return {"error": f"the new file could not be compared with the original: {verdict['reason']}"}
        return {"ok": verdict["verdict"] == "pass", "file": target, "changed": result["coloursChanged"] + result["readabilityRepairs"],
                "problems": [i["message"] for i in verdict["new"]][:8], "look_at": _look_at(result, pbix)}
    except _ERRORS as exc:
        return {"error": str(exc)}
