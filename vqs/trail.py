"""Where does a number come from? Follows one number, visual or page back to its data.

Reads files only. Servers, addresses and paths in the queries are never printed.
"""
from __future__ import annotations

import difflib
import re
from collections import defaultdict, deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from vqs import check as sheets
from vqs.colours import measures_in
from vqs.data.tmdl import _split_declaration, _unquote, without_comments
from vqs.meaning import _leaves
from vqs.pbix import accepts_pbix
from vqs.reach import _NOISE, _blocks, _clean, _formula_of, _named, _refs, _rows
from vqs.theme import _read_json

_ORIGINS = (("Excel.Workbook", "an Excel file"), ("Csv.Document", "a text file"), ("Folder.Files", "a folder of files"), ("SharePoint.", "SharePoint"),
            ("PowerPlatform.Dataflows", "a dataflow"), ("PowerBI.Dataflows", "a dataflow"), ("AnalysisServices.", "another model"), ("Lakehouse.", "a lakehouse"),
            ("OData.Feed", "a web service"), ("Web.Contents", "a web address"), ("Dynamics365BusinessCentral.", "Business Central"), ("Parquet.Document", "a Parquet file"), ("Json.Document(Binary.Decompress", "values typed into the report"),
            ("#table", "values typed into the report"), ("Table.FromRows", "values typed into the report"), ("Table.FromRecords", "values typed into the report"),
            ("Databricks.", "a database"), ("Snowflake.", "a database"), ("GoogleBigQuery.", "a database"), (".Database", "a database"), ("Odbc.", "a database"))
_LONG = 4000
_CUT = "\n(CUT HERE, the answer is too long: ask for fewer names, or for one page)"
_SPAN = re.compile(r""""(?:[^"]|"")*"|'(?:[^'\n]|'')*'|\[[^\]\n]*\]""")
_KPI = {"targetExpression": "Goal", "statusExpression": "Status", "trendExpression": "Trend"}
_PERIODS = {"day", "month", "quarter", "year"}  # words of DATEADD and the like
_PROPERTY = re.compile(r"(?:formatString|dataType|sortByColumn|summarizeBy|sourceColumn|dataCategory|encodingHint|ordinal|variation|extendedProperty|isHidden|"
                       r"isKey|isUnique|isNullable|isDataTypeInferred|isNameInferred|isDefaultLabel|isDefaultImage|isAvailableInMdx|defaultHierarchy)\b")
_LOADER = re.compile(r"\[(?:Kind|Schema|Item|Folder|Folder Path|Extension|Hidden|Content|Attributes)\]|\bRange(?:Start|End)\b")


# ---------------------------------------------------------------- the model

def _dax(value: str, body: list[str]) -> str:
    """Only the formula: it ends at the first property, which is less deep than its own lines.

    A formula between ``` fences is all of those lines, however deep they are.
    """
    fenced: list[str] = []
    if value.strip() == "```" and (end := next((i for i, line in enumerate(body) if line.strip() == "```"), None)) is not None:
        value, fenced, body = "", body[:end], body[end + 1:]
    kept, depth = [value, *fenced], min((len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip()) for line in body if line.strip()), default=0)
    for line in body:
        if len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip()) == depth and (_PROPERTY.match(line.strip()) or _NOISE.match(line.strip())):
            break
        kept.append(line)
    return _clean(kept[0], kept[1:])


def _empty() -> dict[str, Any]:
    return {"functions": {}, "tables": {}, "links": [], "roles": {}, "unseen": {}, "queries": {}, "kpis": {}}


def _table(model: dict[str, Any], name: str) -> dict[str, Any]:
    return model["tables"].setdefault(name, {"columns": {}, "how": "", "text": "", "parts": [], "items": {}})


def _from_tmdl(folder: Path) -> dict[str, Any]:
    model = _empty()
    for file in sorted(folder.rglob("*.tmdl")):
        for header, body in _blocks(file.read_text(encoding="utf-8-sig").splitlines()):
            kind, name, value = _named(header)
            if kind == "table":
                _tmdl_table(_table(model, name), body)
                model["kpis"].update(_kpis(body))
            elif kind == "relationship":
                props = dict(m.groups() for line in body if (m := re.match(r"\s*(\w+):\s*(.+?)\s*$", line)))
                ends = [_split_field(props.get(end, "")) for end in ("fromColumn", "toColumn")]
                model["links"].append((*ends, props.get("isActive") != "false", props.get("crossFilteringBehavior") == "bothDirections", props.get("securityFilteringBehavior")))
            elif kind == "function":
                model["functions"][name] = _dax(value, body)
            elif kind == "expression":
                model["queries"][name] = _clean(header, body)
            elif kind == "role":
                for line, more in _blocks(body):
                    what, table, rule = _named(line)
                    if what == "tablePermission":
                        clean = _clean(rule, more)
                        text = re.split(r"(?m)^(?:columnPermission |metadataPermission:)", clean)[0]
                        if text.strip():
                            model["roles"].setdefault(name, {})[table] = " ".join(text.split())
                        model["unseen"].setdefault(name, []).extend(_barred(table, more))
    return model


def _kpis(body: list[str]) -> dict[str, str]:
    """Goal, status and trend of a measure, under the names of the hidden measures Power BI makes of them."""
    out = {}
    for header, more in _blocks(body):
        kind, name, _ = _named(header)
        at = next((i for i, line in enumerate(more) if line.strip() == "kpi"), None)
        if kind != "measure" or at is None:
            continue
        for line, dax in _blocks(more[at + 1:]):
            part, equals, value = _split_declaration(line)
            if equals and part.strip() in _KPI:
                out[f"_{name} {_KPI[part.strip()]}"] = sheets._one_line(_dax(value.strip(), dax))
    return out


def _barred(table: str, body: list[str]) -> list[str]:
    """What a role cannot see: the table, or columns of it. How deep a line is tells which of them it is about."""
    out, column, depth = [], "", 0
    for line in body:
        text, indent = line.strip(), len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
        if text.startswith("columnPermission "):
            _, column, value = _named(text)
            depth = indent
            out += [f"{table}[{column}]"] if value == "none" else []
        elif re.match(r"metadataPermission\s*:\s*none\b", text):
            out.append(f"{table}[{column}]" if column and indent > depth else table)
    return [table] if table in out else out


def _split_field(text: str) -> tuple[str, str]:
    """Table and column of a TMDL reference such as 'My Table'.Column."""
    found = re.match(r"('(?:[^']|'')+'|[^.]+)\.(.+)$", text)
    return (_unquote(found[1]), _unquote(found[2])) if found else (text, "")


def _tmdl_table(entry: dict[str, Any], body: list[str]) -> None:
    for header, more in _blocks(body):
        kind, name, value = _named(header)
        if _NOISE.match(header):
            continue
        if kind == "column":
            entry["columns"][name] = _dax(value, more) if _split_declaration(header)[1] else _formula_of(header, more)
        elif kind == "partition":
            _loaded(entry, value, _source(more))
        elif kind == "calculationGroup":
            for line, item in _blocks(more):
                what, called, dax = _named(line)
                if what == "calculationItem":
                    entry["items"][called] = _dax(dax, item)


def _loaded(entry: dict[str, Any], how: str, text: str) -> None:
    """Adds a partition; a table can have several, each with a query of its own."""
    entry["how"] = entry["how"] or how
    if text and text not in entry["parts"]:
        entry["parts"].append(text)
        entry["text"] = "\n".join(entry["parts"])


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

    def text(row: dict[str, Any], key: str = "expression") -> str:
        value = row.get(key)
        return "\n".join(map(str, value)) if isinstance(value, list) else value if isinstance(value, str) else ""

    for row in _rows(doc, "relationships"):
        model["links"].append(((str(row.get("fromTable")), str(row.get("fromColumn"))), (str(row.get("toTable")), str(row.get("toColumn"))),
                               row.get("isActive") is not False, row.get("crossFilteringBehavior") == "bothDirections", row.get("securityFilteringBehavior")))
    model["functions"] = {str(row.get("name")): text(row) for row in _rows(doc, "functions")}
    model["queries"] = {str(row.get("name")): text(row) for row in _rows(doc, "expressions")}
    model["roles"] = {str(row.get("name")): {str(p.get("name")): " ".join(text(p, "filterExpression").split()) for p in _rows(row, "tablePermissions") if p.get("filterExpression")}
                      for row in _rows(doc, "roles")}
    for role in _rows(doc, "roles"):
        for table in _rows(role, "tablePermissions"):
            model["unseen"].setdefault(str(role.get("name")), []).extend(
                [*([str(table.get("name"))] if table.get("metadataPermission") == "none" else []),
                 *(f"{table.get('name')}[{c.get('name')}]" for c in _rows(table, "columnPermissions") if c.get("metadataPermission") == "none")])
    for row in _rows(doc, "tables"):
        entry = _table(model, str(row.get("name")))
        entry["columns"] = {str(column.get("name")): text(column) for column in _rows(row, "columns")}
        for source in (part["source"] for part in _rows(row, "partitions") if isinstance(part.get("source"), dict)):
            _loaded(entry, str(source.get("type") or ""), text(source))
        for measure in _rows(row, "measures"):
            kpi = measure.get("kpi") if isinstance(measure.get("kpi"), dict) else {}
            model["kpis"].update({f"_{measure.get('name')} {part}": sheets._one_line(text(kpi, key)) for key, part in _KPI.items() if text(kpi, key)})
        if row.get("calculationGroup"):
            entry["items"] = {str(item.get("name")): text(item) for item in _rows(row["calculationGroup"], "calculationItems")}
    return model


def _model(model: str | Path | None, project: Path) -> dict[str, Any]:
    if model and any(Path(model).rglob("*.tmdl")):
        return _from_tmdl(Path(model))
    found = [Path(model) / "model.bim"] if model else list(project.glob("*.SemanticModel/model.bim"))
    if len(found) != 1 or not found[0].is_file():
        return _empty()
    root = _read_json(found[0])
    if not isinstance(root, dict) or not isinstance(root.get("model", {}), dict):
        raise ValueError("malformed model.bim")  # noqa: TRY004 - blocks as unreadable
    return _from_schema(found[0]) if "model" in root else _empty()  # a .pbix keeps its data model closed


# ---------------------------------------------------------------- what stands on what

def _words(text: str) -> set[str]:
    """Names in [brackets]; formulas are kept on one line, which leaves one space of several."""
    return _refs(" ".join(text.split()))


def _word(name: str) -> str:
    return re.sub(r"\s+", " ", name).casefold()  # a space at the end makes another name


def _bare(dax: str) -> str:
    """A formula without comments and without what stands inside a text."""
    return _SPAN.sub(lambda m: '""' if m[0][0] == '"' else m[0], without_comments(dax))


def _tables_in(bare: str) -> set[str]:
    """Names in 'quotes', and single words that call nothing: DATE( is a function, also next to a table Date."""
    quoted = {m[0][1:-1].replace("''", "'").casefold() for m in _SPAN.finditer(bare) if m[0][0] == "'"}
    rest = _SPAN.sub(lambda m: "[]" if m[0][0] == "[" else " ", bare)
    return quoted | {word.casefold() for word, after in re.findall(r"(?<![\w.])([^\W\d]\w*)(?![\w.])\s*([\[(]?)", rest)
                     if after != "(" and (after or word.casefold() not in _PERIODS)}


class _Graph:
    """Which formula, function, table and calculated column uses which."""

    def __init__(self, dax: dict[str, str], model: dict[str, Any]) -> None:
        self.dax, self.model, self.tables = dax, model, {t.casefold(): t for t in model["tables"]}
        self.measures = {_word(n): n for n in dax}
        self.known: dict[tuple[str, str], list[tuple[str, str]]] = {}
        self.bare: dict[tuple[str, str], str] = {}

    def text(self, node: tuple[str, str]) -> str:
        if node not in self.bare:
            self.bare[node] = _bare(self.formula(node))
        return self.bare[node]

    def formula(self, node: tuple[str, str]) -> str:
        kind, name = node
        if kind == "table":
            entry = self.model["tables"][name]
            return entry["text"] if entry["how"] == "calculated" else ""
        if kind == "column":
            table, column = name.split("\0")
            return self.model["tables"][table]["columns"][column]
        return self.dax[name] if kind == "measure" else self.model["functions"][name]

    def next(self, node: tuple[str, str]) -> list[tuple[str, str]]:
        """Everything the text of one formula names itself."""
        if node not in self.known:
            # Its own columns need no table name.
            self.known[node] = self.named(self.text(node), [node[1].split("\0")[0]] if node[0] in ("column", "table") else [])
        return self.known[node]

    def named(self, bare: str, home: list[str] = ()) -> list[tuple[str, str]]:
        refs, words = _words(bare), _tables_in(bare)
        tables = [t for t in self.model["tables"] if t.casefold() in words]
        return [*(("measure", self.measures[r]) for r in sorted(refs) if r in self.measures),
                *(("function", f) for f in self.model["functions"] if re.search(rf"(?i)(?<![\w.]){re.escape(f)}'?\s*\(", bare)),
                *(("table", t) for t in tables),
                *(("column", f"{t}\0{c}") for t in dict.fromkeys([*tables, *home])
                  for c, dax in self.model["tables"][t]["columns"].items() if dax and _word(c) in refs)]

    def below(self, names: list[str], tables: set[str] = frozenset()) -> dict[str, list[str]]:
        """What the named formulas stand on, nearest first: {"measure": [...], "function": [...], "table": [...], "column": [...]}."""
        todo = deque([*(("measure", n) for n in dict.fromkeys(names) if n in self.dax), *(("table", t) for t in sorted(tables))])
        seen: dict[tuple[str, str], None] = {}
        while todo:
            if (node := todo.popleft()) not in seen:
                seen[node] = None
                todo.extend(self.next(node))
        out: dict[str, list[str]] = {"measure": [], "function": [], "table": [], "column": []}
        for kind, name in seen:
            out[kind].append(name)
        return out

    def above(self, names: set[str]) -> dict[str, str]:
        """{formula: the next one on its way down} for every formula that uses one of `names`, directly or not."""
        users: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        nodes = [*(("measure", n) for n in self.dax), *(("function", f) for f in self.model["functions"]), *(("table", t) for t in self.model["tables"]),
                 *(("column", f"{t}\0{c}") for t, e in self.model["tables"].items() for c, dax in e["columns"].items() if dax)]
        for node in nodes:
            for used in self.next(node):
                users[used].append(node)
        way, todo = {}, deque((("measure", n), n) for n in sorted(names))
        seen = {node for node, _ in todo}
        while todo:
            node, last = todo.popleft()
            for user in users[node]:
                if user not in seen:
                    seen.add(user)
                    if user[0] == "measure":
                        way[user[1]] = last
                    todo.append((user, user[1] if user[0] == "measure" else last))
        return way

    def path(self, table: str, goals: set[str], any_way: bool = False, off_too: bool = True, role: bool = False) -> list[Any] | None:
        """The relationships that carry a filter from a table to the nearest of `goals`, those in use first; None when none does.

        A filter runs from the "to" table to the "from" table, and back only where the relationship says both ways.
        The rule of a security role has a setting of its own for that.
        """
        goals = {g.casefold() for g in goals}
        for only_on in (True, False) if off_too else (True,):
            todo, seen = deque([(table.casefold(), [])]), {table.casefold()}
            while todo:
                here, way = todo.popleft()
                if here in goals:
                    return way
                for link in self.model["links"]:
                    ends = [end[0].casefold() for end in link[:2]]
                    back = link[4] == "bothDirections" if role else link[3] or any_way
                    there = ends[0] if here == ends[1] and not (role and link[4] == "none") else ends[1] if here == ends[0] and back else None
                    if there is not None and there not in seen and (link[2] or not only_on):
                        seen.add(there)
                        todo.append((there, [*way, link]))
        return None

    def crosses(self, names: list[str]) -> bool:
        """Whether a formula changes the direction of a relationship itself."""
        below = self.below(names)
        return any("CROSSFILTER" in self.text((kind, n)).upper() for kind in ("measure", "function") for n in below[kind])

    def apart(self, names: list[str], tables: set[str], also: set[str] = frozenset(), any_way: bool = True) -> list[str]:
        """Those of `tables` that no formula of these numbers uses and no relationship connects with their data.

        `also` are more tables to count as their data. With `any_way` off, also those whose relationships only filter
        in the other direction.
        """
        below = self.below(names)
        nodes = [(kind, n) for kind in ("measure", "function") for n in below[kind]]  # not what a calculated table was made from
        own = {used for node in nodes for kind, used in self.next(node) if kind == "table"}
        words = {r for node in nodes for r in _words(self.text(node))}  # a column can be written without its table
        linked = {end[0].casefold() for link in self.model["links"] for end in link[:2]}
        named = {t for t, e in self.model["tables"].items() if t in own | also or words & {_word(c) for c in e["columns"]}}
        data = {t for t in named if t.casefold() in linked or self.model["tables"][t]["how"] != "calculated"}  # the others only hold a setting
        rows = {self.tables[t.casefold()] for t in tables if t.casefold() in self.tables} - named
        turned_on = any("USERELATIONSHIP" in self.text(node).upper() for node in nodes)
        # A calculation group or a choice of fields works without either.
        return sorted(t for t in rows if data and not (e := self.model["tables"][t])["items"] and "NAMEOF" not in e["text"].upper()
                      and self.path(t, data, any_way, turned_on) is None)


# ---------------------------------------------------------------- charts that nothing connects

_ROWS = re.compile(r"(?i)chart|pie|donut|treemap|funnel|map|table|matrix|card")  # shows a number for every row, bar or place
_ADD_ON = re.compile(r"\d{3}|[0-9A-F]{8}|_")  # its generated name; it may draw anything


def repeats(folder: Path, model_dir: Path | None, dax: dict[str, str], pages: dict[str, list[dict[str, Any]]]) -> Iterator[tuple[str, str | None, str]]:
    """(page, visual, place) of charts and tables in which no number depends on what they are split by.

    Silent where that cannot be seen: in a .pbix or a damaged data model, and next to a calculation group, which can change any number.
    """
    try:
        model = _model(model_dir, folder.parent)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return
    graph = _Graph({**model["kpis"], **dax}, model)
    if any(table["items"] for table in model["tables"].values()):
        return
    for page, visuals in pages.items():
        for visual in visuals:
            card = visual["kind"] == "cardVisual"  # a column there is a figure or an icon of its own; only "Rows" splits
            fields = [f for f in visual["fields"] if f["role"] != "Tooltips" and not (
                card and f["role"] != "Rows" and f["kind"] != "Measure" and f["function"] is None)]
            if not _ROWS.search(visual["kind"]) or _ADD_ON.search(visual["kind"]) or not all(
                    f["kind"] == "Measure" or f["kind"] in ("Column", "HierarchyLevel") and f["table"].casefold() in graph.tables for f in fields):
                continue
            split = [f for f in fields if f["kind"] != "Measure" and f["function"] is None]
            numbers, loose = [f for f in fields if f not in split], [f["table"] for f in split]
            for number in numbers:  # when one does respond, a flat line next to it can be a target
                names, also = ([number["name"]], set()) if number["kind"] == "Measure" else ([], {graph.tables[number["table"].casefold()]})
                loose = graph.apart(names, set(loose), also, any_way=False)
            blind = [f["shown"] for f in split if f["table"].casefold() in {t.casefold() for t in loose}]
            if numbers and blind:
                same, each = (" and ".join(list(dict.fromkeys(some))[:3]) for some in ([f["shown"] for f in numbers], blind))
                yield page, visual["id"], f"“{visual['label']}” shows the same {same} for every {each}"


# ---------------------------------------------------------------- where a number comes from

@accepts_pbix("report")
def about(report: str | Path, names: list[str], limit: int = 60_000) -> str:
    """Each named number, visual or page with everything that decides what it shows."""
    from vqs.source_paths import resolve_project_input

    if not names or not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError("name a page, a visual's title or a number")
    source, model_dir = resolve_project_input(str(report))
    try:
        view = sheets.View(Path(source), model_dir, whole=True)
    except FileNotFoundError as exc:
        raise ValueError(f"the report is incomplete, {Path(str(exc.filename)).name} is missing") from exc
    model = _model(model_dir, Path(source).parent)
    view.dax = {**model["kpis"], **view.dax}
    graph = _Graph(view.dax, model)
    answers = [_about(view, graph, name) for name in dict.fromkeys(n.strip() for n in names)]
    if sum(len(text) + 2 for text in answers) > limit:
        answers = [_shorter(text, limit // len(answers) - 2) for text in answers]
    return "\n\n".join(answers)


def _shorter(text: str, limit: int) -> str:
    """Within the limit; the list of pages gives way first, the formulas and what follows them last."""
    if len(text) <= limit:
        return text
    start = re.search(r"\n\n(?=(?:FORMULAS|FUNCTIONS THEY|TABLES BEHIND|CALCULATION GROUPS|RELATIONSHIPS|SECURITY ROLES)\b)", text)
    pages, rest = (text[:start.start()], text[start.start():]) if start else (text, "")
    room = min(len(pages), max(limit - len(rest), limit // 4))
    return "".join(part if len(part) <= size else part[:max(0, size - len(_CUT))].rsplit("\n", 1)[0] + _CUT for part, size in ((pages, room), (rest, limit - room)))


def _find(view: Any, name: str) -> tuple[dict[str, list[tuple[dict[str, Any], list[str]]]], set[str], set[str]]:
    """({page: [(visual, its numbers to follow)]}, the formulas `name` stands for, the pages meant as a whole)."""
    wanted = name.casefold()
    for same in (lambda text: text.casefold() == wanted, lambda text: wanted in text.casefold()):
        whole = {p for p in view.pages if same(view.names.get(p, p)) or p.casefold() == wanted}
        numbers = {*view.dax, *(n for p in view.pages for v in view.rows[p] for f in v["fields"] if f["kind"] == "Measure" for n in (f["name"], f["shown"]))}
        if whole and not any(map(same, numbers)):
            return {p: [(v, view.measures(v)) for v in view.rows[p] if v["fields"]] for p in whole}, set(), whole
        # A page can have the name of its main number: then both are meant.
        found, formulas = defaultdict(list), {n for n in view.dax if same(n)}
        for page in view.pages:
            for visual in (v for v in view.rows[page] if v["fields"]):
                if page in whole:
                    found[page].append((visual, view.measures(visual)))
                    continue
                if any(same(t) for t in (visual["title"], visual["label"], visual["id"]) if t):
                    found[page].append((visual, view.measures(visual)))
                    continue
                fields = [f for f in visual["fields"] if same(f["name"]) or same(f["shown"])]
                own = [*(f["name"] for f in fields if f["kind"] == "Measure"), *(n for n in view.measures(visual) if same(n))]
                if fields or own:
                    found[page].append((visual, own or view.measures(visual)))
                    formulas |= set(own)
        if found or formulas:
            return found, formulas, whole
    every = [*(view.names.get(p, p) for p in view.pages), *(t for p in view.pages for v in view.rows[p] if v["fields"] for t in (v["title"] or v["label"], *(f["shown"] for f in v["fields"]))), *view.dax]
    near = difflib.get_close_matches(name, dict.fromkeys(every), 5, 0.5)
    raise ValueError(f"nothing in this report is called “{name}”" + (f"; close names: {', '.join(near)}" if near else ""))


def _kind(doc: dict[str, Any]) -> tuple[str, set[str]]:
    """How readers get to a page that is not a normal tab, and the tables whose selected value it is opened for."""
    bound = doc.get("pageBinding") if isinstance(doc.get("pageBinding"), dict) else {}
    kind = str(doc.get("type") or bound.get("type"))
    if kind == "Tooltip":
        return " (shown when pointing at a visual)", set()
    if kind != "Drillthrough":
        return " (hidden)" if doc.get("visibility") == "HiddenInViewMode" else "", set()
    fields = [f["fieldExpr"] for f in _rows(bound, "parameters") if isinstance(f.get("fieldExpr"), dict)]
    chosen = ", ".join(dict.fromkeys(name for f in fields if (name := sheets._field(f)[1])))
    return f" (drill-through: opened from another page for one selected {chosen or 'value'})", {v for f in fields for p, v in _leaves(f) if p[-1] == "Entity" and isinstance(v, str)}


def _about(view: Any, graph: _Graph, name: str) -> str:
    places, formulas, whole = _find(view, name)
    lines, used, tables, way = [f"ABOUT “{name}”"], sorted(formulas), set(), graph.above(formulas) if formulas else {}
    through: dict[str, None] = {}
    summed: set[str] = set()  # tables whose columns a visual adds up without a formula
    written = any(v["writes"] for page in whole for v in view.rows[page])  # a sentence can be a number
    if not any(places.values()) and not written and not any(set(view.measures(v)) & way.keys() for rows in view.rows.values() for v in rows):
        lines.append("  no number is shown there" if whole else "  no page shows it")
    alike: dict[tuple[str, ...], list[str]] = {}  # what is on a page: the pages where exactly that is
    for page, doc in view.pages.items():
        start = len(lines)
        rows = places.get(page, [])
        listed = {id(v) for v, _ in rows}
        # The same formula under another name than the one asked for.
        rows = [*rows, *((v, hits) for v in view.rows[page] if id(v) not in listed and (hits := [n for n in dict.fromkeys(view.measures(v)) if n in formulas]))]
        listed = {id(v) for v, _ in rows}
        # Visuals that show the number inside another one, such as a difference or a sentence.
        more = [(v, hits) for v in view.rows[page] if id(v) not in listed and (hits := [n for n in dict.fromkeys(view.measures(v)) if n in way])]
        if page in whole:  # a sentence written by a formula has no fields
            used += [n for v in view.rows[page] if not v["fields"] for n in v["writes"]]
        if not rows and not more and page not in whole:
            continue
        kind, chosen = _kind(doc)
        tables |= chosen
        lines += [*(f"{line} (all pages)" for line in view.everywhere), *sheets._filter_lines(doc, view.pane_hidden)]
        if page in whole:
            lines += view.page_text(page)
        slicers = [v for v in view.rows[page] if "slicer" in v["kind"].casefold() and v["fields"]]
        kept = list(dict.fromkeys(measures_in([doc.get("filterConfig"), view.root.get("filterConfig")])))  # a formula can decide which rows stay
        used += kept
        tables |= sheets._kept_tables(doc) | sheets._kept_tables(view.root)
        numbers = [*(n for v, own in (*rows, *more) for n in (*own, *v["kept_by"])), *kept]
        # Column totals and what the rows are split by: a slicer changes those as well.
        fields = {graph.tables.get(f["table"].casefold(), "") for v, _ in (*rows, *more) if v not in slicers for f in v["fields"] if f["kind"] != "Measure"}
        for slicer in (s for s in slicers if id(s) not in listed | {id(v) for v, _ in more}):
            tables |= {f["table"] for f in slicer["fields"] if f["table"]}
            lines += [_line(view, slicer), *_idle(view, graph, slicer, numbers, fields)]
        for visual, own in sorted((*rows, *more), key=lambda r: (r[0]["box"] or (0, 0))[1::-1]):
            lines += [_line(view, visual), *(_idle(view, graph, visual, numbers, fields) if visual in slicers else [])]
            off = {link.get("source") for link in _rows({"x": doc.get("visualInteractions") or []}, "x") if link.get("target") == visual["id"] and link.get("type") == "NoFilter"}
            if deaf := [s["label"] for s in slicers if s["id"] in off]:
                lines.append(f"    THIS SLICER DOES NOT CHANGE IT: {', '.join(deaf)}")
            tables |= {f["table"] for f in visual["fields"] if f["kind"] != "Measure" and f["table"]} | visual["kept_tables"]
            used += visual["kept_by"]
            lines += _same_in_every_row(graph, visual, own)
            if id(visual) not in listed:
                lines.append(f"    shows it through {', '.join(own[:4])}")
                for step in own:
                    while step in way:
                        through[step] = None
                        step = way[step]
                continue
            used += own
            summed |= {f["table"] for f in visual["fields"] if f["function"] is not None}
        alike.setdefault(tuple(lines[start:]), []).append(f"{view.names.get(page, page)}{kind}")
        del lines[start:]
    for body, names in alike.items():
        lines += ["", f"PAGE {names[0]}", *([f"  exactly the same on: {', '.join(names[1:])}"] if names[1:] else []), *body]
    return "\n".join([*lines, *_origins(view, graph, used, tables, through, summed)])


def _same_in_every_row(graph: _Graph, visual: dict[str, Any], asked: list[str]) -> list[str]:
    """Warns when a chart splits one of its numbers by a table that no filter carries over to it."""
    if "slicer" in visual["kind"].casefold():
        return []
    split = {f["table"] for f in visual["fields"] if f["kind"] in ("Column", "HierarchyLevel") and f["function"] is None}
    every = list(dict.fromkeys(f["name"] for f in visual["fields"] if f["kind"] == "Measure"))
    added = {graph.tables.get(f["table"].casefold(), "") for f in visual["fields"] if f["function"] is not None}
    out: dict[tuple[str, str, str], list[str]] = {}
    for names, also, called in (*(([n], set(), n) for n in every if n in asked), *([([], added, "the figures it adds up")] if added else [])):
        if loose := graph.apart(names, split, also):
            out.setdefault(("NO RELATIONSHIP connects", f"{', '.join(loose)} with", ""), []).append(called)
        elif not graph.crosses(names) and (loose := graph.apart(names, split, also, any_way=False)):
            out.setdefault(("NO FILTER runs from", f"{', '.join(loose)} to", " (switched off, or only the other way)"), []).append(called)
    alone = len(every) + bool(added) == 1
    return [f"    {what} {tables} the tables of {'its number' if alone else ', '.join(numbers[:5])}{why}: every row or bar may show the same number" for (what, tables, why), numbers in out.items()]


def _idle(view: Any, graph: _Graph, slicer: dict[str, Any], numbers: list[str], fields: set[str]) -> list[str]:
    """Says when choosing something in a slicer cannot change these numbers."""
    its = {f["table"] for f in slicer["fields"] if f["table"]}
    if not its or not numbers:
        return []
    if len(graph.apart(numbers, its, fields)) == len(its):
        return ["    DOES NOT CHANGE THESE NUMBERS: no relationship or formula connects them"]
    if len(graph.apart(numbers, its, fields, any_way=False)) == len(its) and not graph.crosses(numbers):
        return ["    PROBABLY DOES NOT CHANGE THESE NUMBERS: the relationships between them filter only the other way"]
    return []


def _line(view: Any, visual: dict[str, Any]) -> str:
    return sheets._line(visual, view.fixed) + (" (hidden until a button shows it)" if visual["later"] else "")


def _origins(view: Any, graph: _Graph, used: list[str], tables: set[str], through: dict[str, None], summed: set[str]) -> list[str]:
    """Formulas step by step, then what they stand on: functions, tables, relationships and security roles."""
    model, lines = graph.model, []
    shown = {graph.tables[t.casefold()] for t in tables if t.casefold() in graph.tables}
    below, all_ = graph.below(used), graph.below(used, shown)
    groups = {t: graph.named(_bare("\n".join(model["tables"][t]["items"].values()))) for t in sorted(all_["table"]) if model["tables"][t]["items"]}
    if near := {name for found in groups.values() for kind, name in found if kind == "table"} - groups.keys():
        all_ = graph.below(used, shown | near)

    def formula(name: str, long: int) -> str:
        dax = _private(view.dax[name], None)
        return f"  {name} = {dax if len(dax) <= long else f'{dax[:long - 300]} ... {dax[-250:]}'}"  # what it returns is at its end

    if used and not view.dax:
        lines += ["", "FORMULAS", *sheets._formulas(view.dax, [], set(used))]
    elif used:
        missing = sorted(set(used) - view.dax.keys())
        lines += ["", "FORMULAS", *view.note, *([f"  no formula found for: {', '.join(missing)}"] if missing else []), *(formula(n, _LONG) for n in below["measure"])]
    if steps := [n for n in through if n not in below["measure"]]:
        lines += ["", "FORMULAS THAT USE IT", *(formula(n, 700) for n in steps[:15]), *([f"  and {len(steps) - 15} more"] if len(steps) > 15 else [])]
    if below["function"]:
        lines += ["", "FUNCTIONS THEY CALL", *(f"  {n} = {_private(sheets._one_line(model['functions'][n]), _LONG)}" for n in below["function"])]
    columns: dict[str, set[str]] = defaultdict(set)
    for one in all_["column"]:
        table, column = one.split("\0")
        columns[table].add(column)
    behind = [t for t in sorted(set(all_["table"]) - groups.keys()) if model["tables"][t]["columns"] or model["tables"][t]["text"]]
    if behind:
        lines += ["", "TABLES BEHIND IT", *(f"  {t}: {_told(model, t, columns[t])}" for t in behind)]
    if groups:
        lines += ["", "CALCULATION GROUPS (each can change every formula)"]
    for t, found in groups.items():
        items = [f"{n} = {_private(sheets._one_line(d), 300)}" for n, d in model["tables"][t]["items"].items()]
        uses = [name for kind, name in found if kind == "measure"]
        lines.append(f"  {t}: {'; '.join(items[:12])}" + (f"; and {len(items) - 12} more" if len(items) > 12 else "")
                     + (f"; formulas they use: {', '.join(uses[:40])}" + (f" and {len(uses) - 40} more" if len(uses) > 40 else "") if uses else ""))
    data = {graph.tables[t.casefold()] for t in summed if t.casefold() in graph.tables}
    base = (set(below["table"]) - groups.keys() | data) or set(behind)
    lines += _links(graph, set(behind), base)
    rules = []
    for role, table, rule in ((role, *row) for role, rows in model["roles"].items() for row in rows.items()):
        way = graph.path(table, base, off_too=False, role=True)  # a rule on a connected table takes rows away here too
        if way is not None or table in behind:
            note = " (through a relationship)" if way else " (no relationship takes this rule to the number)" if way is None and base else ""
            rules.append(f"  readers in role {_private_value(role)} see only {table} where {_private(rule)}{note}")
    rules += [f"  readers in role {_private_value(role)} cannot see {', '.join(hidden[:6])}" for role, names in model["unseen"].items()
              if (hidden := [n for n in names if n.split("[")[0] in behind])]
    if rules:
        lines += ["", "SECURITY ROLES", *rules[:8], *([f"  and {len(rules) - 8} more rules"] if len(rules) > 8 else [])]
    return lines


_UNUSUAL = ((r"Value\.NativeQuery|\[\s*Query\s*=", "a handwritten database query, which may leave rows out"),
            (r"Number\.Random", "random numbers"), (r"Table\.Distinct\b", "removes repeated rows"),
            (r"Table\.ReplaceValue\([^()]*,\s*null\s*,", "puts a value where there was none"),
            (r"Table\.RemoveRowsWithErrors\b", "drops rows with errors"))


def behind_pages(view: Any, model_dir: str | Path | None, project: Path, most: int = 40,
                 *, cache: dict[str, Any] | None = None) -> list[str]:
    """What the data queries leave out, the relationships and what else changes the numbers readers see, in a few lines."""
    try:
        model = cache["model"] if cache is not None and "model" in cache else _model(model_dir, project)
        if cache is not None:
            cache["model"] = model
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return ["DATA QUERIES", "  the data model is damaged and could not be read: say so"]
    if not model["tables"]:
        return []
    graph = _Graph({**model["kpis"], **view.dax}, model)
    visuals = [v for rows in view.rows.values() for v in rows]
    own = {graph.tables[t.casefold()] for v in visuals for f in v["fields"] if f["kind"] != "Measure" and (t := f["table"]).casefold() in graph.tables}
    names = [n for v in visuals for n in view.measures(v)]
    base, used = set(graph.below(names)["table"]), set(graph.below(names, own)["table"]) | own
    for table in sorted(used):  # a table in between can leave rows out, and its relationship can be switched off
        for goal in (base - {table}, used - {table}):
            used = used | {graph.tables[end[0].casefold()] for link in graph.path(table, goal) or [] for end in link[:2]}
    odd, plain, unread = [], [], []
    for table in sorted(used):
        entry = model["tables"][table]
        queries = [_with_queries(model, part) for part in entry["parts"]]
        text = "\n".join(queries)
        if entry["items"]:
            facts = []
        elif entry["how"] == "calculated":
            safe = _private(sheets._one_line(entry["text"]), limit=None)
            choices = re.findall(r"""\(\s*"((?:[^"]|"")*)"\s*,\s*(?i:NAMEOF)\s*\(\s*(.+?)\s*\)\s*,""", safe)
            if choices:
                facts = ["choice of fields: " + ", ".join(f"{label} → {field}" for label, field in choices[:12])]
            elif safe:
                facts = [f"calculated table: {_private(safe, 260)}"]
            else:
                facts = []
        elif not queries or entry["how"] in ("entity", "directLake"):
            unread.append(table)
            continue
        else:
            facts = _left_out(queries) + [said for pattern, said in _UNUSUAL if re.search(pattern, text)]
            facts += ["values typed into the report"] if any(k in text for k, label in _ORIGINS if label == "values typed into the report") else []
        (odd if facts else plain).append((table, facts))
    lines = [f"  {table}: {'; '.join(facts)}" for table, facts in odd[:most]]
    lines += [f"  and {len(odd) - most} more tables with such steps"] if len(odd) > most else []
    if plain:
        lines.append(f"  no such steps found: {', '.join(t for t, _ in plain[:most])}" + (f" and {len(plain) - most} more" if len(plain) > most else ""))
    if unread:
        lines.append(f"  no query in the files, so rows may be left out at the source: {', '.join(unread[:most])}" + (f" and {len(unread) - most} more" if len(unread) > most else ""))
    lines = ["DATA QUERIES (rows left out or changed before they reach the report)", *lines] if lines else []
    links = _links(graph, used, used)[1:]
    lines += [*links[:most + 1], *([f"  and {len(links) - most - 1} more"] if len(links) > most + 1 else [])]
    if groups := sorted(t for t, e in model["tables"].items() if e["items"]):
        lines.append(f"CALCULATION GROUPS (each can change every formula): {', '.join(groups[:10])}")
        for t in groups[:6]:
            items = [f"{n} = {_private(sheets._one_line(d), 180)}" for n, d in list(model["tables"][t]["items"].items())[:8]]
            if items:
                lines.append(f"  {t}: {'; '.join(items)}")
    if roles := sorted(model["roles"].keys() | model["unseen"].keys()):
        lines.append(f"SECURITY ROLES (their readers see less): {', '.join(_private_value(r) for r in roles[:10])}")
        for role in roles[:8]:
            parts = [f"{t} where {_private(rule)}" for t, rule in model["roles"].get(role, {}).items()]
            if unseen := model["unseen"].get(role):
                parts.append("cannot see " + ", ".join(unseen[:6]))
            if parts:
                lines.append(f"  role {_private_value(role)}: {'; '.join(parts[:6])}")
    return lines


def used_calculated_columns(view: Any, model_dir: str | Path | None, project: Path, most: int = 30,
                            *, cache: dict[str, Any] | None = None) -> list[str]:
    """DAX of calculated columns shown on pages, used in filters, or referenced by used measures."""
    try:
        model = cache["model"] if cache is not None and "model" in cache else _model(model_dir, project)
        if cache is not None:
            cache["model"] = model
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return []
    if not model["tables"]:
        return []
    graph = _Graph({**model["kpis"], **view.dax}, model)
    visuals = [v for rows in view.rows.values() for v in rows]
    names = [n for v in visuals for n in view.measures(v)]
    direct: set[str] = set()

    def add_col(table_name: Any, col_name: Any) -> None:
        if isinstance(table_name, str) and isinstance(col_name, str) and (t := graph.tables.get(table_name.casefold())):
            cols = model["tables"][t]["columns"]
            match = col_name if col_name in cols else next((c for c in cols if c.casefold() == col_name.casefold()), None)
            if match and cols.get(match):
                direct.add(f"{t}\0{match}")

    for v in visuals:
        for f in v.get("fields") or ():
            if f.get("kind") == "Column":
                add_col(f.get("table"), f.get("name"))
        for table_name, col_name in v.get("kept_cols") or ():
            add_col(table_name, col_name)
    root = getattr(view, "root", None)
    pages = getattr(view, "pages", None)
    for holder in ([root, *(pages.values() if isinstance(pages, dict) else ())] if isinstance(root, dict) or isinstance(pages, dict) else ()):
        if isinstance(holder, dict) and holder.get("filterConfig"):
            for table_name, col_name in sheets._column_refs(holder.get("filterConfig")):
                add_col(table_name, col_name)
    all_cols = list(dict.fromkeys([*sorted(direct), *graph.below(names)["column"]]))
    out = []
    for item in all_cols[:most]:
        table, col = item.split("\0", 1)
        if dax := model["tables"].get(table, {}).get("columns", {}).get(col):
            out.append(f"  {table}[{col}] = {_private(sheets._one_line(dax), 500)}")
    if len(all_cols) > most:
        out.append(f"  and {len(all_cols) - most} more calculated columns")
    return out


def _told(model: dict[str, Any], table: str, columns: set[str]) -> str:
    entry = model["tables"][table]
    text, parts = entry["text"], []
    if entry["how"] == "calculated":
        safe = _private(sheets._one_line(text), limit=None)
        choices = re.findall(r"""\(\s*"((?:[^"]|"")*)"\s*,\s*(?i:NAMEOF)\s*\(\s*(.+?)\s*\)\s*,""", safe)
        parts.append("a choice of fields: " + ", ".join(f"{label} → {field}" for label, field in choices[:30]) if choices
                     else f"made by a formula: {_private(safe, 700)}")
    elif entry["how"] in ("entity", "directLake"):
        parts.append("read directly from a lakehouse or warehouse")
    elif text:
        queries = [_with_queries(model, part) for part in entry["parts"]]
        text = "\n".join(queries)
        origin = dict.fromkeys(label for key, label in _ORIGINS if key in text)
        parts.append("loaded from " + " and ".join(origin) if origin else "loaded by a query VQS cannot describe")
        if "Value.NativeQuery" in text or re.search(r"\[\s*Query\s*=", text):
            parts.append("by a handwritten database query, which may leave rows out")
        parts += _left_out(queries)
    parts += [f"column {c} = {_private(sheets._one_line(entry['columns'][c]), 700)}" for c in sorted(columns)]
    return "; ".join(parts) or "no source found"


def _with_queries(model: dict[str, Any], text: str) -> str:
    """A query with the queries it loads from."""
    seen, todo = set(), [text]
    while todo:
        one = todo.pop()
        for name in model["queries"].keys() - seen:
            if re.search(rf'(?<![\w"]){re.escape(name)}(?!\w)|#"{re.escape(name)}"', one):
                seen.add(name)
                todo.append(model["queries"][name])
    return "\n".join([text, *(model["queries"][name] for name in sorted(seen))])


def _left_out(queries: list[str]) -> list[str]:
    """The rows the queries of one table leave out; filters that need not all hold are not told as if they did."""
    each = []
    for query in queries:
        said = []
        if rows := _kept_rows(query):
            lead = ("combines several sources and has these row filters, which need not apply to every row: "
                    if re.search(r"Table\.(?:Combine|NestedJoin|Join)\b", query) else "keeps only rows where ")
            said.append(lead + "; ".join(rows[:6]))
        if first := re.search(r"Table\.FirstN\([^()]*,\s*([1-9]\d*)\s*\)", query):  # the first 0 only make an empty table
            said.append(f"keeps only the first {first[1]} rows")
        each.append(said)
    different = list(dict.fromkeys(" and ".join(said) or "keeps all rows" for said in each))
    if len(different) == 1:
        return [f"the query {said}" for said in each[0]]
    more = f" | and {len(different) - 4} more kinds" if len(different) > 4 else ""
    return [f"its {len(queries)} queries do not keep the same rows. One " + " | another ".join(different[:4]) + more]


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
            out.append(_private(" ".join(rule[1].split())))
    return list(dict.fromkeys(out))


_PRIVATE_QUOTED = re.compile(
    r'\\|@|//|"/|/.*/|[A-Za-z]:/|\blocalhost(?::\d+)?\b|(?:^|["\s])\.{1,2}/|'
    r'(?i:\b(?:secrets?|creds?|credentials?|tokens?|passwd|passwords?|private|internal|keys?|config|etc|home|users?|var|tmp|mnt|opt|srv|uploads?)/)|'
    r'\w\.[A-Za-z]{2,}|\d\.\d+\.\d'
)
_PRIVATE_BARE = re.compile(
    r'(?:https?://\S+|//\S+|[A-Za-z]:[\\/]\S*|\b[^\s"\']+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b|\blocalhost(?::\d+)?\b|'
    r'(?i:\b(?:secrets?|creds?|credentials?|tokens?|passwd|passwords?|private|internal|keys?|config)/\S*))'
)


def _private_value(text: str) -> str:
    """Redact bare unquoted paths, URLs, emails and localhost references from labels such as role names or filter values."""
    return _PRIVATE_BARE.sub("...", text)


def _private(text: str, limit: int | None = 200) -> str:
    """Without texts that look like an address, a path or a person's e-mail; a long one is cut."""
    text = re.sub(r'"(?:[^"]|"")*"', lambda m: '"..."' if _PRIVATE_QUOTED.search(m[0]) else m[0], text)
    return text if limit is None or len(text) <= limit else text[:limit] + " ..."


def _links(graph: _Graph, tables: set[str], base: set[str]) -> list[str]:
    """Relationships between the tables, and those in between that carry a filter to the number's own tables."""
    same = {t.casefold() for t in tables}
    wanted = [link for link in graph.model["links"] if all(end[0].casefold() in same for end in link[:2])]
    for table in sorted(tables - base):
        wanted += [link for link in graph.path(table, base) or [] if link not in wanted]
    lines = [f"  {a[0]}[{a[1]}] → {b[0]}[{b[1]}]" + (", filters both ways" if both else "") + ("" if on else ", SWITCHED OFF unless a formula turns it on")
             for a, b, on, both, _ in wanted]
    return ["", "RELATIONSHIPS (the table after → filters the one before it)", *lines] if lines else []
