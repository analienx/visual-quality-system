"""Where does a number come from, and what can a changed formula reach?

`about` follows one number, visual or page back to its data. `reach` compares two models and names the visuals that show
a changed formula; when anything else in the model changed it answers "every page", never a guess.
Reads files only. Servers, addresses and paths in the queries are never printed.
"""
from __future__ import annotations

import difflib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from vqs import check as sheets
from vqs.data.tmdl import _split_declaration, _unquote
from vqs.meaning import _leaves, _visuals
from vqs.pbix import accepts_pbix
from vqs.theme import _read_json

_NOISE = re.compile(r"(?:lineageTag|sourceLineageTag|displayFolder|changedProperty|annotation|description)\b")
_NOISE_KEYS = {"lineageTag", "sourceLineageTag", "displayFolder", "changedProperties", "annotations", "description", "modifiedTime", "structureModifiedTime"}
_NOISE_FILES = {".platform", "diagramLayout.json"}
_ORIGINS = (("Excel.Workbook", "an Excel file"), ("Csv.Document", "a text file"), ("Folder.Files", "a folder of files"), ("SharePoint.", "SharePoint"),
            ("PowerPlatform.Dataflows", "a dataflow"), ("PowerBI.Dataflows", "a dataflow"), ("AnalysisServices.", "another model"), ("Lakehouse.", "a lakehouse"),
            ("OData.Feed", "a web service"), ("Web.Contents", "a web address"), ("Json.Document(Binary.Decompress", "values typed into the report"),
            ("#table", "values typed into the report"), ("Table.FromRows", "values typed into the report"), ("Table.FromRecords", "values typed into the report"),
            ("Databricks.", "a database"), ("Snowflake.", "a database"), ("GoogleBigQuery.", "a database"), (".Database", "a database"), ("Odbc.", "a database"))
_LONG = 4000
_PROPERTY = re.compile(r"(?:formatString|dataType|sortByColumn|summarizeBy|sourceColumn|dataCategory|encodingHint|ordinal|variation|extendedProperty|isHidden|"
                       r"isKey|isUnique|isNullable|isDataTypeInferred|isNameInferred|isDefaultLabel|isDefaultImage|isAvailableInMdx|defaultHierarchy)\b")
_LOADER = re.compile(r"\[(?:Kind|Schema|Item|Folder|Folder Path|Extension|Hidden|Content|Attributes)\]|\bRange(?:Start|End)\b")


# ---------------------------------------------------------------- the model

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
    return "\n".join([header, *(line.strip() for line in body if line.strip() and not _NOISE.match(line.strip()) and not line.strip().startswith("///"))])


def _dax(value: str, body: list[str]) -> str:
    """Only the formula, without the properties below it."""
    return "\n".join(line for line in _clean(value, body).splitlines() if not _PROPERTY.match(line))


def _empty() -> dict[str, Any]:
    return {"measures": {}, "functions": {}, "tables": {}, "links": [], "roles": {}, "queries": {}, "rest": {}, "dax": {}}


def _table(model: dict[str, Any], name: str) -> dict[str, Any]:
    return model["tables"].setdefault(name, {"columns": {}, "how": "", "text": "", "items": {}})


def _from_tmdl(folder: Path) -> dict[str, Any]:
    model = _empty()
    for file in sorted(folder.rglob("*.tmdl")):
        for header, body in _blocks(file.read_text(encoding="utf-8-sig").splitlines()):
            kind, name, value = _named(header)
            whole, key = _clean(header, body), f"{kind} {name}".strip()
            if kind == "table":
                _tmdl_table(model, name, body)
                continue
            model["rest"][key] = whole
            if kind == "relationship":
                props = dict(m.groups() for line in body if (m := re.match(r"\s*(\w+):\s*(.+?)\s*$", line)))
                ends = [_split_field(props.get(end, "")) for end in ("fromColumn", "toColumn")]
                model["links"].append((*ends, props.get("isActive") != "false", props.get("crossFilteringBehavior") == "bothDirections"))
            elif kind == "function":
                model["functions"][name] = _dax(value, body)
                model["dax"][key] = whole
            elif kind == "expression":
                model["queries"][name] = whole
            elif kind == "role":
                model["dax"][key] = whole
                for line, more in _blocks(body):
                    what, table, rule = _named(line)
                    if what == "tablePermission":
                        model["roles"].setdefault(name, {})[table] = " ".join(_clean(rule, more).split())
    return model


def _split_field(text: str) -> tuple[str, str]:
    """Table and column of a TMDL reference such as 'My Table'.Column."""
    found = re.match(r"('(?:[^']|'')+'|[^.]+)\.(.+)$", text)
    return (_unquote(found[1]), _unquote(found[2])) if found else (text, "")


def _tmdl_table(model: dict[str, Any], table: str, body: list[str]) -> None:
    entry = _table(model, table)
    for header, more in _blocks(body):
        kind, name, value = _named(header)
        whole, key = _clean(header, more), f"table {table}, {kind} {name}".strip()
        if kind == "measure":
            model["measures"][name] = _clean(value, more)
            continue
        if _NOISE.match(header):
            continue
        model["rest"][key] = whole
        if kind == "column":
            entry["columns"][name] = _dax(value, more) if _split_declaration(header)[1] else ""
            if entry["columns"][name]:
                model["dax"][key] = whole
        elif kind == "partition":
            entry["how"], entry["text"] = value, _source(more)
            if value == "calculated":
                model["dax"][key] = whole
        elif kind == "calculationGroup":
            model["dax"][key] = whole
            for line, item in _blocks(more):
                what, called, dax = _named(line)
                if what == "calculationItem":
                    entry["items"][called] = _dax(dax, item)
        elif kind not in ("hierarchy", "refreshPolicy"):
            model["dax"][key] = whole


def _source(body: list[str]) -> str:
    """The query or formula of a partition."""
    for header, more in _blocks(body):
        kind, _, value = header.partition("=")
        if kind.strip() in ("source", "expression"):
            return "\n".join([value.strip(" `"), *(line.strip() for line in more)]).strip(" `\n")
    return ""


def _from_schema(file: Path) -> dict[str, Any]:
    """The same from a model.bim, which templates and older projects have."""
    model, root = _empty(), _read_json(file)
    doc = root.get("model") if isinstance(root, dict) else None
    if not isinstance(doc, dict):
        raise ValueError("malformed model.bim")  # noqa: TRY004 - callers treat ValueError as unreadable

    def rows(holder: Any, key: str) -> list[dict[str, Any]]:
        found = holder.get(key) if isinstance(holder, dict) else None
        return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []

    def text(value: Any) -> str:
        return "\n".join(map(str, value)) if isinstance(value, list) else value if isinstance(value, str) else ""

    def whole(row: Any, *without: str) -> str:
        return json.dumps({k: v for k, v in row.items() if k not in _NOISE_KEYS and k not in without}, sort_keys=True, ensure_ascii=False)

    lists = {"tables": "table", "relationships": "relationship", "roles": "role", "expressions": "expression", "functions": "function"}
    model["rest"]["model"] = whole(doc, *lists)
    for plural, kind in lists.items():
        for row in rows(doc, plural):
            name = str(row.get("name"))
            if kind != "table":
                model["rest"][f"{kind} {name}"] = whole(row)
            if kind in ("role", "function"):
                model["dax"][f"{kind} {name}"] = "\n".join([text(row.get("expression")), *(text(p.get("filterExpression")) for p in rows(row, "tablePermissions"))])
            if kind == "relationship":
                model["links"].append(((str(row.get("fromTable")), str(row.get("fromColumn"))), (str(row.get("toTable")), str(row.get("toColumn"))),
                                       row.get("isActive") is not False, row.get("crossFilteringBehavior") == "bothDirections"))
            elif kind == "function":
                model["functions"][name] = text(row.get("expression"))
            elif kind == "expression":
                model["queries"][name] = text(row.get("expression"))
            elif kind == "role":
                model["roles"][name] = {str(p.get("name")): " ".join(text(p["filterExpression"]).split()) for p in rows(row, "tablePermissions") if p.get("filterExpression")}
    for row in rows(doc, "tables"):
        name, entry = str(row.get("name")), _table(model, str(row.get("name")))
        for measure in rows(row, "measures"):
            model["measures"][str(measure.get("name"))] = "\n".join([text(measure.get("expression")), whole(measure, "name", "expression")])
        model["rest"][f"table {name}"] = whole(row, "measures", "columns", "partitions")
        for column in rows(row, "columns"):
            key, dax = f"table {name}, column {column.get('name')}", text(column.get("expression"))
            entry["columns"][str(column.get("name"))], model["rest"][key] = dax, whole(column)
            if dax:
                model["dax"][key] = dax
        for part in rows(row, "partitions"):
            source, key = part.get("source") if isinstance(part.get("source"), dict) else {}, f"table {name}, partition {part.get('name')}"
            entry["how"], entry["text"], model["rest"][key] = str(source.get("type") or ""), text(source.get("expression")), whole(part)
            if entry["how"] == "calculated":
                model["dax"][key] = entry["text"]
        for item in rows(row.get("calculationGroup"), "calculationItems"):
            entry["items"][str(item.get("name"))] = text(item.get("expression"))
            model["dax"][f"table {name}, calculationItem {item.get('name')}"] = text(item.get("expression"))
    return model


def read_model(model: str | Path | None, project: Path) -> dict[str, Any] | None:
    """Everything formulas depend on; None when there is no readable model."""
    if model and Path(model).is_dir():
        if any(Path(model).rglob("*.tmdl")):
            return _from_tmdl(Path(model))
        file = Path(model) / "model.bim"
        return _from_schema(file) if file.is_file() else None
    found = list(project.glob("*.SemanticModel/model.bim"))
    try:
        return _from_schema(found[0]) if len(found) == 1 else None
    except RecursionError as exc:
        raise ValueError("malformed model.bim") from exc


def _refs(text: str) -> set[str]:
    """Names in [brackets]; DAX does not care about upper and lower case."""
    return {name.replace("]]", "]").casefold() for name in re.findall(r"\[((?:[^\[\]]|\]\])+)\]", text)}


def _mentions(name: str, text: str) -> bool:
    """A table or function used in DAX, with or without quotes."""
    quoted = re.escape(name.replace("'", "''"))
    return re.search(rf"(?i)'{quoted}'|(?<![\w'\[.]){re.escape(name)}(?=\s*[\[,)(])", text) is not None


# ---------------------------------------------------------------- what a change can reach

def _others(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes().replace(b"\r\n", b"\n") for p in sorted(root.rglob("*"))
            if p.is_file() and p.suffix.casefold() != ".tmdl" and p.name != "model.bim" and p.name not in _NOISE_FILES and ".pbi" not in p.relative_to(root).parts}


def reach(base: str | Path | None, head: str | Path | None, report: str | Path) -> dict[str, Any]:
    """{"formulas": {name: (before, after)}, "visuals": {name: {(page, visual or None)}}, "every": reason or None, "only_formulas"}.

    `visuals` is only complete when `every` is None. Over-inclusion costs a picture; leaving a page out would be a false pass.
    """
    out: dict[str, Any] = {"formulas": {}, "visuals": {}, "every": None, "only_formulas": False}
    folder = Path(report)
    try:
        was, now = (read_model(m, Path(m).parent) if m else None for m in (base, head))
        if was is None or now is None:
            return {**out, "every": "the formulas cannot be read"}
        other = _others(Path(base)) != _others(Path(head))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return {**out, "every": f"the model cannot be read: {exc}"}
    names = [n for n in {**was["measures"], **now["measures"]} if was["measures"].get(n) != now["measures"].get(n)]
    out["formulas"] = {n: (was["measures"].get(n), now["measures"].get(n)) for n in names}
    changed = sorted(k for k in was["rest"].keys() | now["rest"].keys() if was["rest"].get(k) != now["rest"].get(k))
    if changed or other:
        shown = "; ".join(changed[:4]) + (f" and {len(changed) - 4} more" if len(changed) > 4 else "")
        out["every"] = f"changed outside the formulas: {shown or 'model files'}"
    out["only_formulas"] = not (changed or other)
    uses: dict[str, set[str]] = defaultdict(set)
    for measures in (was["measures"], now["measures"], sheets._extension(folder)):
        for name, dax in measures.items():
            for ref in _refs(dax):
                uses[ref].add(name.casefold())
    places = _places(folder)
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
        out[place] = {value.casefold() for _, value in _leaves(doc) if isinstance(value, str)}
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


# ---------------------------------------------------------------- where a number comes from

@accepts_pbix("report")
def about(report: str | Path, names: list[str], limit: int | None = None) -> str:
    """Each named number, visual or page with everything that decides what it shows."""
    from vqs.source_paths import resolve_project_input

    if not names or not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError("name a page, a visual's title or a number")
    source, model_dir = resolve_project_input(str(report))
    view = sheets.View(Path(source), model_dir, whole=True)
    model = read_model(model_dir, Path(source).parent) or _empty()
    text = "\n\n".join(_about(view, model, name.strip()) for name in dict.fromkeys(names))
    if limit and len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0] + "\n(CUT HERE: ask for fewer names at once)"
    return text


def _find(view: Any, name: str) -> dict[str, list[tuple[dict[str, Any], list[str]]] | None]:
    """{page: [(visual, its measures to follow)], or None for the whole page} that `name` stands for."""
    wanted = name.casefold()

    def meant(visual: dict[str, Any], same: Any) -> list[str] | None:
        if any(same(t) for t in (visual["title"], visual["label"], visual["id"]) if t):
            return view.measures(visual)
        own = [f for f in visual["fields"] if same(f["name"]) or same(f["shown"])]
        other = [n for n in view.measures(visual) if same(n)]
        return [*(f["name"] for f in own if f["kind"] == "Measure"), *other] or view.measures(visual) if own or other else None

    for same in (lambda text: text.casefold() == wanted, lambda text: wanted in text.casefold()):
        if pages := [p for p in view.pages if same(view.names.get(p, p)) or p.casefold() == wanted]:
            return dict.fromkeys(pages)
        found = {}
        for page in view.pages:
            if hits := [(v, own) for v in view.rows[page] if v["fields"] and (own := meant(v, same)) is not None]:
                found[page] = hits
        if found:
            return found
        # A formula that no visual shows directly: the visuals whose formulas use it.
        if known := {n for n in view.dax if same(n)}:
            return {p: hits for p in view.pages if (hits := [(v, sorted(known)) for v in view.rows[p] if known & set(sheets._with_used(view.dax, set(view.measures(v))))])}
    every = [*(view.names.get(p, p) for p in view.pages), *(t for p in view.pages for v in view.rows[p] if v["fields"] for t in (v["title"] or v["label"], *(f["shown"] for f in v["fields"]))), *view.dax]
    near = difflib.get_close_matches(name, dict.fromkeys(every), 5, 0.5)
    raise ValueError(f"nothing in this report is called “{name}”" + (f"; close names: {', '.join(near)}" if near else ""))


_KIND = {"Drillthrough": " (drill-through: opened from another page for one selected value)", "Tooltip": " (shown when pointing at a visual)"}


def _about(view: Any, model: dict[str, Any], name: str) -> str:
    places, lines, used, tables = _find(view, name), [f"ABOUT “{name}”"], set(), set()
    if not places:
        lines.append("  no page shows it")
        used = {n for n in view.dax if n.casefold() == name.casefold()}
    for page, chosen in places.items():
        rows = [(v, view.measures(v)) for v in view.rows[page]] if chosen is None else chosen
        doc = view.pages[page]
        kind = _KIND.get(str(doc.get("type"))) or (" (hidden)" if doc.get("visibility") == "HiddenInViewMode" else "")
        lines += ["", f"PAGE {view.names.get(page, page)}{kind}", *(f"{line} (all pages)" for line in view.everywhere), *sheets._filter_lines(view.pages[page], view.pane_hidden)]
        if chosen is None:
            lines += view.page_text(page)
        slicers = [v for v in view.rows[page] if "slicer" in v["kind"].casefold() and v["fields"]]
        lines += [sheets._line(v, view.fixed) for v in slicers if not any(v is r for r, _ in rows)]
        for visual, own in sorted((r for r in rows if r[0]["fields"]), key=lambda r: (r[0]["box"] or (0, 0))[1::-1]):
            lines.append(sheets._line(visual, view.fixed))
            off = {link.get("source") for link in _rows(view.pages[page], "visualInteractions") if link.get("target") == visual["id"] and link.get("type") == "NoFilter"}
            if deaf := [s["label"] for s in slicers if s["id"] in off]:
                lines.append(f"    THIS SLICER DOES NOT CHANGE IT: {', '.join(deaf)}")
            used |= set(own)
            tables |= {f["table"] for f in visual["fields"] if f["kind"] != "Measure" and f["table"]}
            if loose := _loose(view, model, visual):
                lines.append(f"    NO RELATIONSHIP connects {', '.join(loose)} with the tables of its number: every row or bar may show the same number")
    return "\n".join([*lines, *_origins(view, model, used, tables)])


def _loose(view: Any, model: dict[str, Any], visual: dict[str, Any]) -> list[str]:
    """Tables on a visual that no relationship, not even a switched-off one, connects with the tables its numbers use."""
    if "slicer" in visual["kind"].casefold() or not (own := [f["name"] for f in visual["fields"] if f["kind"] == "Measure"]):
        return []
    texts = [view.dax[n] for n in sheets._with_used(view.dax, set(own))]
    for inner in (functions := dict(model["functions"])):
        if any(_mentions(inner, text) for text in texts):
            texts.append(functions[inner])
    words = {n.casefold() for text in texts for n in _refs(text)}  # a column can be written without its table
    linked = {t.casefold() for (a, _), (b, _), *_ in model["links"] for t in (a, b)}
    named = {t for t, entry in model["tables"].items() if any(_mentions(t, text) for text in texts) or words & {c.casefold() for c in entry["columns"]}}
    group = {t.casefold(): t.casefold() for t in model["tables"]}

    def root(table: str) -> str:
        while group.get(table, table) != table:
            table = group[table]
        return table

    for (a, _), (b, _), *_ in model["links"]:
        group[root(a.casefold())] = root(b.casefold())
    ends = {root(t.casefold()) for t in named if t.casefold() in linked or model["tables"][t]["how"] != "calculated"}  # the others only hold a setting
    same = {t.casefold(): t for t, entry in model["tables"].items() if not entry["items"] and "NAMEOF" not in entry["text"].upper()}
    split = {f["table"].casefold() for f in visual["fields"] if f["kind"] in ("Column", "HierarchyLevel") and f["function"] is None}
    return sorted(same[t] for t in split & same.keys() if same[t] not in named and root(t) not in ends) if ends else []


def _rows(holder: Any, key: str) -> list[dict[str, Any]]:
    found = holder.get(key) if isinstance(holder, dict) else None
    return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []


def _origins(view: Any, model: dict[str, Any], used: set[str], tables: set[str]) -> list[str]:
    """Formulas step by step, then what they stand on: functions, tables, links and security roles."""
    known = {t.casefold(): t for t in model["tables"]}
    tables = {known[t.casefold()] for t in tables if t.casefold() in known}
    named: set[str] = set()
    measures = {n.casefold(): n for n in view.dax}
    chain, functions, todo = [], [], sorted(used)
    columns: dict[str, set[str]] = defaultdict(set)
    texts = [(None, n) for n in todo] + [(t, None) for t in sorted(tables)]
    while texts:
        table, name = texts.pop(0)
        if name is not None:
            if name in chain or name not in view.dax:
                continue
            chain.append(name)
            body = view.dax[name]
        else:
            entry = model["tables"][table]
            body = "\n".join([entry["text"] if entry["how"] == "calculated" else "", *(entry["columns"][c] for c in columns[table])])
        refs = _refs(body)
        texts += [(None, measures[r]) for r in sorted(refs) if r in measures and measures[r] not in chain]
        more = [body]
        for function, inner in model["functions"].items():
            if function not in functions and _mentions(function, body):
                functions.append(function)
                more.append(inner)
                refs |= _refs(inner)
        for table in model["tables"]:
            new = {c for c, dax in model["tables"][table]["columns"].items() if dax and c.casefold() in refs} - columns[table]
            if any(_mentions(table, text) for text in more) and (table not in named or new):
                named.add(table)
                tables.add(table)
                columns[table] |= new
                texts.append((table, None))
    lines = []
    if chain or used:
        lines += ["", "FORMULAS", *sheets._formulas(view.dax, list(view.note), used, _LONG)]
    if functions:
        lines += ["", "FUNCTIONS THEY CALL", *(f"  {n} = {sheets._one_line(model['functions'][n])[:_LONG]}" for n in functions)]
    groups = {t for t, entry in model["tables"].items() if entry["items"]}
    if shown := [t for t in sorted(tables - groups) if model["tables"][t]["columns"] or model["tables"][t]["text"]]:
        lines += ["", "TABLES BEHIND IT", *(f"  {t}: {_told(model, t, columns[t])}" for t in shown)]
    if groups:
        lines += [f"  {t} (calculation group) can change every measure: " + "; ".join(f"{n} = {sheets._one_line(d)[:160]}" for n, d in list(model["tables"][t]["items"].items())[:12])
                  for t in sorted(groups & tables)]
    if model["tables"]:
        lines += _links(model, set(shown))
    rules = [f"  readers in role {role} see only {table} where {_private(rule)[:200]}" for role, rows in model["roles"].items() for table, rule in rows.items() if table in tables]
    if rules:
        lines += ["", "SECURITY ROLES", *rules[:8], *([f"  and {len(rules) - 8} more rules"] if len(rules) > 8 else [])]
    return lines


def _told(model: dict[str, Any], table: str, columns: set[str]) -> str:
    entry = model["tables"][table]
    text, parts = entry["text"], []
    if entry["how"] == "calculated":
        choices = re.findall(r"""\(\s*"((?:[^"]|"")*)"\s*,\s*(?i:NAMEOF)\s*\(\s*(.+?)\s*\)\s*,""", text)
        parts.append("a choice of fields: " + ", ".join(f"{label} → {field}" for label, field in choices[:30]) if choices
                     else f"made by a formula: {sheets._one_line(text)[:700]}")
    elif entry["how"] in ("entity", "directLake"):
        parts.append("read directly from a lakehouse or warehouse")
    elif text:
        seen, todo = set(), [text]
        while todo:  # queries that load from other queries
            one = todo.pop()
            for name in model["queries"].keys() - seen:
                if re.search(rf'(?<![\w"]){re.escape(name)}(?!\w)|#"{re.escape(name)}"', one):
                    seen.add(name)
                    todo.append(model["queries"][name])
        text = "\n".join([text, *(model["queries"][name] for name in sorted(seen))])
        origin = dict.fromkeys(label for key, label in _ORIGINS if key in text)
        parts.append("loaded from " + " and ".join(origin) if origin else "loaded by a query VQS cannot describe")
        if "Value.NativeQuery" in text or re.search(r"\[\s*Query\s*=", text):
            parts.append("by a handwritten database query, which may leave rows out")
        if rows := _kept_rows(text):
            parts.append("the query keeps only rows where " + "; ".join(rows[:6]))
        if first := re.search(r"Table\.FirstN\([^()]*,\s*(\d+)\s*\)", text):
            parts.append(f"the query keeps only the first {first[1]} rows")
    parts += [f"column {c} = {sheets._one_line(entry['columns'][c])[:700]}" for c in sorted(columns)]
    return "; ".join(parts) or "no source found"


def _kept_rows(query: str) -> list[str]:
    """The conditions of Table.SelectRows, without anything that looks like an address or a path."""
    out = []
    for start in re.finditer(r"Table\.SelectRows\(", query):
        depth, quoted, end = 1, False, start.end()
        while end < len(query) and depth:
            quoted ^= query[end] == '"'
            depth += 0 if quoted else (query[end] in "([{") - (query[end] in ")]}")
            end += 1
        inside = query[start.end():end - 1]
        if (rule := re.search(r"\beach\b(.+)$", inside, re.DOTALL)) and not _LOADER.search(rule[1]):
            out.append(_private(" ".join(rule[1].split()))[:200])
    return list(dict.fromkeys(out))


def _private(text: str) -> str:
    """Without texts that look like an address, a path or a person's e-mail."""
    return re.sub(r'"[^"]*"', lambda m: '"..."' if re.search(r"[\\/@]|\.\w{2,}", m[0]) else m[0], text)


def _links(model: dict[str, Any], tables: set[str]) -> list[str]:
    """Relationships between the tables."""
    same = {t.casefold(): t for t in model["tables"]}
    links = [((same.get(a[0].casefold(), a[0]), a[1]), (same.get(b[0].casefold(), b[0]), b[1]), on, both) for a, b, on, both in model["links"]]
    lines = [f"  {a[0]}[{a[1]}] → {b[0]}[{b[1]}]" + (", filters both ways" if both else "") + ("" if on else ", SWITCHED OFF unless a formula turns it on")
             for a, b, on, both in links if a[0] in tables and b[0] in tables]
    return ["", "RELATIONSHIPS", *lines] if lines else []
