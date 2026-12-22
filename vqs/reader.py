"""Reader test: do the pages still say the same thing? Small models that see only the pictures answer the same
questions about the original and the result. The data is identical, so a changed answer means the change altered
what the page tells people. `vqs look` writes the prompts; the caller's own model reads; VQS only compares.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from vqs.meaning import _visuals
from vqs.xray import _visual_title

_MAPS = {"shapemap", "filledmap", "map", "azuremap"}
_BARS = ("barchart", "columnchart")
_SLICES = {"piechart", "donutchart", "treemap", "funnel"}
_PER_PAGE = 8


def questions(report: Path, pages: list[str]) -> dict[str, dict[str, str]]:
    """{page: {id: question}} from the visuals the page has; nothing here depends on what was changed."""
    visuals, out = _visuals(report), {}
    for n, page in enumerate(pages, 1):
        asked, cards, titles = [], False, Counter()
        # A title is text from the report: one short line, so it cannot pose as another instruction.
        found = [(str((d.get("visual") or {}).get("visualType", "")).casefold(),
                  " ".join((_visual_title(d) or "").replace('"', "'").split())[:80], d)
                 for (p, _), d in visuals.items() if p == page and not d.get("isHidden")]
        titles.update(t for _, t, _ in found if t)
        for kind, title, doc in found:
            cards = cards or "card" in kind or kind in ("kpi", "gauge")
            if not title or titles[title] > 1:
                continue
            if kind in _MAPS:
                asked.append(f'In "{title}", which coloured place has the highest value? Go by the title and any legend.')
            elif kind.endswith(_BARS):
                asked.append(f'In "{title}", which category has the longest bar?')
            elif kind in _SLICES:
                asked.append(f'In "{title}", which item is the largest?')
            elif kind in ("tableex", "pivottable") and "Conditional" in json.dumps(doc):
                asked.append(f'In "{title}", which rows show a figure in red? Give the first column, or none.')
        if cards:
            asked.insert(0, "Which cards show their big number in red, amber or green instead of the usual text colour? "
                            "Give the card titles, or none.")
        out[page] = {f"p{n}q{i}": q for i, q in enumerate(asked[:_PER_PAGE], 1)}
    return out


def write_prompts(out: Path, rows: list[dict[str, Any]], baseline: Path) -> list[str]:
    """One prompt file per side for pages that exist on both; returns their paths."""
    rows = [r for r in rows if "before" in r and "after" in r]
    asked = questions(baseline, [r["page"] for r in rows])
    rows = [r for r in rows if asked[r["page"]]]
    if not rows:
        return []
    (out / "questions.json").write_text(json.dumps(
        {i: {"page": r["name"], "question": q} for r in rows for i, q in asked[r["page"]].items()},
        indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    paths = []
    for side in ("before", "after"):
        lines = ["You are a busy manager glancing at dashboard pages. Open only the pictures below, nothing else.",
                 "Answer from what you see, in a few words. Do not guess: answer \"unreadable\" if you cannot tell.", ""]
        for r in rows:
            lines += [f"Picture: {Path(r[side]).resolve()}", *(f"  {i}: {q}" for i, q in asked[r["page"]].items()), ""]
        lines.append('Reply with only one JSON object, for example {"p1q1": "none", "p1q2": "Europe"}.')
        path = out / f"reader-{side}.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        paths.append(str(path))
    return paths


def _normal(answer: Any) -> frozenset[str]:
    """Wording-tolerant form: no brackets, case, punctuation or order."""
    if isinstance(answer, list):
        answer = ", ".join(map(str, answer))
    text = re.sub(r"\([^)]*\)", " ", str(answer)).casefold().replace("−", "-")
    parts = (re.sub(r"[^\w%.+-]+", " ", p).strip(" .") for p in re.split(r"[,;\n]", text))
    return frozenset(p for p in parts if p)


def _answers(folder: Path, side: str, asked: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for path in sorted(folder.glob(f"answers-{side}*.json")):
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(doc, dict) or not asked.keys() & doc.keys():
            raise ValueError(f"{path.name} is not a JSON object with the question ids as keys")
        out.append(doc)
    if not out:
        raise ValueError(f"no answers-{side}*.json in {folder}; give reader-{side}.txt to a small model and save its reply")
    return out


def _majority(replies: list[dict[str, Any]], key: str) -> tuple[frozenset[str] | None, str]:
    given = [(_normal(r[key]), str(r[key])) for r in replies if key in r]
    counts = Counter(n for n, _ in given)
    if counts:
        best, count = counts.most_common(1)[0]
        if best and best != {"unreadable"} and count * 2 > len(replies):
            return best, next(raw for n, raw in given if n == best)
    return None, " / ".join(sorted({raw for _, raw in given})) or "no answer"


def compare(folder: str | Path) -> dict[str, Any]:
    """Majority answers before and after; changed ones fail, unclear ones never count as a pass."""
    folder = Path(folder)
    asked = json.loads((folder / "questions.json").read_text(encoding="utf-8"))
    if not isinstance(asked, dict) or not all(isinstance(q, dict) for q in asked.values()):
        raise ValueError("malformed questions.json; run vqs look again")
    before, after = (_answers(folder, side, asked) for side in ("before", "after"))
    changed, unclear = [], []
    for key, item in asked.items():
        (was, was_text), (now, now_text) = _majority(before, key), _majority(after, key)
        row = {"id": key, "page": item.get("page"), "question": item.get("question"), "before": was_text, "after": now_text}
        if was is None:
            unclear.append(row)
        elif was != now:
            (changed if now is not None or len(after) > 1 else unclear).append(row)
    return {"tool": "vqs.reader", "verdict": "fail" if changed else "blocked" if unclear else "pass",
            "readers": {"before": len(before), "after": len(after)}, "questions": len(asked),
            "changed": changed, "unclear": unclear}
