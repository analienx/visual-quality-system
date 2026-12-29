"""What can a changed formula reach?

Compares two models and names the visuals that show a changed formula; when anything else in the model changed it
answers "every page", never a guess. Reads files only.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from vqs import check as sheets
from vqs.data.tmdl import _split_declaration, _unquote
from vqs.meaning import _leaves, _model_digest, _visuals
from vqs.pbir import _resolve_model_dir
from vqs.theme import _read_json

_NOISE = re.compile(r"(?:lineageTag|sourceLineageTag|displayFolder|changedProperty|annotation|description)\b")
_NOISE_KEYS = {"lineageTag", "sourceLineageTag", "displayFolder", "changedProperties", "annotations", "description", "modifiedTime", "structureModifiedTime"}
_NOISE_FILES = {".platform", "diagramLayout.json"}
_FENCE = re.compile(r"(?:^|(?<== ))```$")  # of TMDL: alone on a line, or after "=" at its end


def _blocks(lines: list[str]) -> list[tuple[str, list[str]]]:
    """(header, lines below it) for each object at the indentation of the first line."""
    out: list[tuple[str, list[str]]] = []
    fenced, depth = False, None
    for line in lines:
        text = line.strip()
        if not fenced and (not text or text.startswith("///")):
            continue
        indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
        depth = indent if depth is None else depth
        if not fenced and indent <= depth:
            out.append((text, []))
        elif out:
            out[-1][1].append(line)
        if text.count("```") % 2:
            fenced = not fenced
    return out


def _named(header: str) -> tuple[str, str, str]:
    """(kind, name, what follows the =) of a header."""
    kind, _, rest = header.partition(" ")
    name, _, value = _split_declaration(rest)
    return kind, _unquote(name.strip()), value.strip()


def _clean(header: str, body: list[str]) -> str:
    """The text of an object without marks that change nothing readers see."""
    lines = [header, *(line.strip() for line in body if line.strip() and not _NOISE.match(line.strip()) and not line.strip().startswith("///"))]
    return "\n".join(kept for line in lines if (kept := _FENCE.sub("", line).rstrip()))


def _depth(line: str) -> int:
    return len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())


def _formula_of(header: str, body: list[str]) -> str:
    """The formula of a calculated column, after the = or as a property; empty for a column that is loaded."""
    _, equals, value = _split_declaration(header)
    if equals:
        return _clean(value, body)
    for at, line in enumerate(body):
        if found := re.match(r"\s*expression\s*[:=](.*)", line):
            own = []
            for more in body[at + 1:]:
                if more.strip() and _depth(more) <= _depth(line):
                    break
                own.append(more)
            return _clean(found[1].strip(), own)
    return ""


def _add(texts: dict[str, str], key: str, text: str) -> None:
    texts[key] = f"{texts[key]}\n{text}" if key in texts else text  # a repeated name hides nothing


def _from_tmdl(model: dict[str, dict[str, str]], folder: Path) -> None:
    for file in sorted(folder.rglob("*.tmdl")):
        for header, body in _blocks(file.read_text(encoding="utf-8-sig").splitlines()):
            kind, name, _ = _named(header)
            if kind == "table":
                _tmdl_table(model, name, body)
                continue
            for part in ("rest", "dax") if kind in ("function", "role") else ("rest",):
                _add(model[part], f"{kind} {name}".strip(), _clean(header, body))


def _tmdl_table(model: dict[str, dict[str, str]], table: str, body: list[str]) -> None:
    for header, more in _blocks(body):
        kind, name, value = _named(header)
        if kind == "measure":
            _add(model["measures"], name, _clean(value, more))
        elif not _NOISE.match(header):
            loaded = kind == "column" and not _formula_of(header, more) or kind == "partition" and value != "calculated"
            for part in ("rest",) if loaded or kind in ("hierarchy", "refreshPolicy") else ("rest", "dax"):
                _add(model[part], f"table {table}, {kind} {name}".strip(), _clean(header, more))


def _rows(holder: Any, key: str) -> list[dict[str, Any]]:
    found = holder.get(key, []) if isinstance(holder, dict) else None
    if not isinstance(found, list) or not all(isinstance(r, dict) for r in found):
        raise ValueError(f"malformed {key}")
    return found


def _text(row: dict[str, Any], *without: str) -> str:
    """Everything an object says, its formula first."""
    row = {"expression": row.get("expression"), **{k: v for k, v in row.items() if k not in _NOISE_KEYS and k not in without}}
    return "\n".join(str(v) if path[0] == "expression" else f"{'.'.join(map(str, path))}: {v}" for path, v in _leaves(row) if v is not None)


def _from_schema(model: dict[str, dict[str, str]], file: Path) -> None:
    """The same from a model.bim, which templates and older projects have."""
    root = _read_json(file)
    doc = root.get("model") if isinstance(root, dict) else None
    if isinstance(root, dict) and "model" not in root:
        raise ValueError("this file keeps its data model closed")
    kinds = {"relationships": "relationship", "roles": "role", "expressions": "expression", "functions": "function"}
    for plural, kind in kinds.items():
        for row in _rows(doc, plural):
            for part in ("rest", "dax") if kind in ("function", "role") else ("rest",):
                _add(model[part], f"{kind} {row.get('name')}", _text(row))
    _add(model["rest"], "model", _text(doc, "tables", *kinds))
    for table in _rows(doc, "tables"):
        name = f"table {table.get('name')}"
        for measure in _rows(table, "measures"):
            _add(model["measures"], str(measure.get("name")), _text(measure, "name"))
        for part in ("rest", "dax"):
            _add(model[part], name, _text(table, "measures", "columns", "partitions"))
        for plural, kind in (("columns", "column"), ("partitions", "partition")):
            for row in _rows(table, plural):
                source = row.get("source")
                own = row.get("expression") if kind == "column" else isinstance(source, dict) and source.get("type") == "calculated"
                for part in ("rest", "dax") if own else ("rest",):
                    _add(model[part], f"{name}, {kind} {row.get('name')}", _text(row))


def read_model(model: str | Path | None, report: Path) -> dict[str, dict[str, str]]:
    """Measures, every other object ("rest"), and those of the rest that hold formulas ("dax")."""
    out: dict[str, dict[str, str]] = {"measures": {}, "rest": {}, "dax": {}}
    if model and any(Path(model).rglob("*.tmdl")):
        _from_tmdl(out, Path(model))
    elif model:
        _from_schema(out, Path(model) / "model.bim")
    # Measures written in the report itself, on top of a shared model.
    file = report / "definition" / "reportExtensions.json"
    for table in _rows(_read_json(file), "entities") if file.is_file() else []:
        for measure in _rows(table, "measures"):
            _add(out["measures"], str(measure.get("name")), _text(measure, "name"))
        _add(out["rest"], f"formulas in the report, {table.get('name')}", _text(table, "measures"))
    return out


def _refs(text: str) -> set[str]:
    """Names in [brackets]; DAX does not care about upper and lower case."""
    return {name.replace("]]", "]").casefold() for name in re.findall(r"\[((?:[^\[\]]|\]\])+)\]", text)}


def _others(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes().replace(b"\r\n", b"\n") for p in sorted(root.rglob("*"))
            if p.is_file() and p.suffix.casefold() != ".tmdl" and p.name != "model.bim" and p.name not in _NOISE_FILES and ".pbi" not in p.relative_to(root).parts}


def reach(base: str | Path, base_model: str | Path | None, head: str | Path, head_model: str | Path | None) -> dict[str, Any] | None:
    """{"formulas": {name: (before, after)}, "visuals": {name: {(page, visual or None)}}, "every": reason or None}; None when nothing changed.

    `visuals` is only complete when `every` is None. Over-inclusion costs a picture; leaving a page out would be a false pass.
    """
    if bool(base_model) != bool(head_model) and all(
            _resolve_model_dir(Path(r))[1] == "model_reference_remote" for r in (base, head)):
        base_model = head_model = None  # both show an online model; the one lying next to one of them is not theirs
    files = [Path(r) / "definition" / "reportExtensions.json" for r in (base, head)]
    own = [f.read_bytes().replace(b"\r\n", b"\n") if f.is_file() else b"" for f in files]
    if own[0] == own[1] and _model_digest(base_model) == _model_digest(head_model):
        return None
    out: dict[str, Any] = {"formulas": {}, "visuals": {}, "every": None}
    if bool(base_model) != bool(head_model):
        return {**out, "every": "only one of the two models can be read"}
    try:
        was, now = read_model(base_model, Path(base)), read_model(head_model, Path(head))
        other = bool(base_model) and _others(Path(base_model)) != _others(Path(head_model))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        return {**out, "every": f"the formulas cannot be read: {exc}"}
    names = [n for n in {**was["measures"], **now["measures"]} if was["measures"].get(n) != now["measures"].get(n)]
    out["formulas"] = {n: (was["measures"].get(n), now["measures"].get(n)) for n in names}
    changed = sorted(k for k in was["rest"].keys() | now["rest"].keys() if was["rest"].get(k) != now["rest"].get(k))
    if changed or other:
        shown = "; ".join(changed[:4]) + (f" and {len(changed) - 4} more" if len(changed) > 4 else "")
        out["every"] = f"changed outside the formulas: {shown or 'model files'}"
    uses: dict[str, set[str]] = defaultdict(set)
    for measures in (was["measures"], now["measures"]):
        for name, dax in measures.items():
            for ref in _refs(dax):
                uses[ref].add(name.casefold())
    places = _places(Path(head))
    for name in names:
        reached, todo = set(), [name.casefold()]
        while todo:
            if (one := todo.pop()) not in reached:
                reached.add(one)
                todo += uses[one]
        for key, dax in now["dax"].items():
            if not reached & _refs(dax):
                continue
            table = re.match(r"table (.+), partition ", key)
            if table and re.search(r"(?i)\bNAMEOF\s*\(", dax):  # a choice of fields: only visuals that offer the choice
                reached.add(table[1].casefold())
            else:
                out["every"] = out["every"] or f"{name} is also used outside the formulas, by {key}"
        out["visuals"][name] = {place for place, words in places.items() if reached & words or "\0any" in words}
        if (None, None) in out["visuals"][name]:
            out["every"] = out["every"] or f"{name} is used by a filter on all pages"
    return out


def _places(report: Path) -> dict[tuple[str | None, str | None], set[str]]:
    """Every word in a visual, a page or the report, lower case. A bookmark changes nothing before someone clicks it."""
    docs: dict[tuple[str | None, str | None], Any] = dict(_visuals(report))
    docs |= {(f.parent.name, None): _read_json(f) for f in (report / "definition" / "pages").glob("*/page.json")}
    docs[(None, None)] = _read_json(report / "definition" / "report.json")
    out = {}
    for place, doc in docs.items():
        texts = [value for _, value in _leaves(doc) if isinstance(value, str)]
        out[place] = {text.casefold() for text in texts}.union(*(_refs(text) for text in texts if "[" in text))  # a calculation made in a visual names formulas too
        out[place] |= {part[1] for text in texts if (part := re.fullmatch(r"_(.+) (?:goal|status|trend)", text.casefold()))}  # hidden measures of a KPI
        if "qnavisual" in out[place]:  # its question can name any formula
            out[place].add("\0any")
    return out


def changed_formulas(found: dict[str, Any], report: str | Path) -> list[dict[str, Any]]:
    """What `reach` found, for people: each changed formula, before and after, and where readers see it."""
    names, docs = sheets._page_names(Path(report)), _visuals(Path(report))
    out = []
    for name, (was, now) in found["formulas"].items():
        places = sorted(f"{names.get(page, page)}" + (f": “{sheets._facts(docs[page, visual])['label']}”" if visual else " (filter)")
                        for page, visual in found["visuals"].get(name, ()) if page)
        before, after = window(was, now)
        out.append({"formula": name, "was": before, "now": after, "shown_on": list(dict.fromkeys(places))[:8], "places": len(places)})
    return out


def window(before: str | None, after: str | None, around: int = 140) -> tuple[str, str]:
    """Both texts in one line, cut to where they differ."""
    texts = [" ".join((t or "").split()) for t in (before, after)]
    same = next((i for i, (a, b) in enumerate(zip(*texts)) if a != b), min(map(len, texts)))
    start = max(0, same - around)
    return tuple(("... " if start and t else "") + t[start:same + around] + (" ..." if len(t) > same + around else "") or "(none)" for t in texts)
