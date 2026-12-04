"""Static acyclicity gate for TMDL semantic models (no-cycles check).

Steps 1-2 of the handover gate, generalized from proven session
probes: parse every DAX measure/calculated column and every M query
(shared expressions plus table partitions) from a ``*.SemanticModel``
definition folder, build reference graphs, and report cycles. Pure
static analysis — no engine, no Desktop, no network. The live-engine
confirmation (step 3) stays a Modeling MCP procedure, not code here.

A returned cycle is a list of node ids forming the loop, last element
repeating the first. DAX nodes look like ``measure:Table.Name``;
M nodes are query names (``Table|Partition`` for partitions).

DAX extraction shares :mod:`vqs.data.tmdl` with the binding checker so
multiline expressions, calculated columns, and quoted identifiers parse
one way. Qualified ``'Table'[Name]`` references resolve exactly;
unsupported or unreadable model files block the gate (``OSError``)
instead of silently narrowing the graph.
"""
from __future__ import annotations

import glob
import os
import re

from vqs.data.tmdl import extract_objects

_TABLE_QUOTED = re.compile(r"^table '(.+)'$", re.MULTILINE | re.IGNORECASE)
_TABLE_BARE = re.compile(r"^table (\S+)$", re.MULTILINE | re.IGNORECASE)
_EXPRESSION = re.compile(
    r"^expression\s+('([^']+)'|([^\s=]+))\s*=\s*(.*?)(?=^expression\s|\Z)",
    re.MULTILINE | re.DOTALL | re.IGNORECASE)
_PARTITION_M = re.compile(
    r"^\tpartition\s+('([^']+)'|([^\s=]+))\s*=\s*m\s*$(.*?)(?=^\t\S|\Z)",
    re.MULTILINE | re.DOTALL | re.IGNORECASE)
_EXPRESSION_ANY = re.compile(
    r"^expression\s+('([^']+)'|([^\s=]+))",
    re.MULTILINE | re.IGNORECASE)
_PARTITION_ANY = re.compile(
    r"^[ \t]*partition\s+('([^']+)'|([^\s=]+))",
    re.MULTILINE | re.IGNORECASE)
_QUALIFIED = re.compile(
    r"'((?:[^']|'')+)'\s*\[([^\[\]]+)\]|([A-Za-z_][\w]*)\s*\[([^\[\]]+)\]")
_BARE_REF = re.compile(r"\[([^\[\]]+)\]")
_LET = re.compile(r"(?<![\w])let(?![\w])")
_IN = re.compile(r"(?<![\w])in(?![\w])")
_M_PLACEHOLDER = re.compile(r"\x00(\d+)\x00")


def _table_name(text: str) -> str | None:
    match = _TABLE_QUOTED.search(text) or _TABLE_BARE.search(text)
    return match.group(1) if match else None


def _m_string_end(code: str, start: int) -> int:
    """Index just past a string's closing quote; -1 when unterminated."""
    index, size = start, len(code)
    while index < size:
        if code[index] == '"':
            if code[index + 1:index + 2] == '"':
                index += 2
            else:
                return index + 1
        else:
            index += 1
    return -1


def _m_quoted_content(code: str, start: int) -> tuple[str, int]:
    """Parse #"..." content from start; ("", -1) when unterminated."""
    chars: list[str] = []
    index, size = start, len(code)
    while index < size:
        if code[index] == '"':
            if code[index + 1:index + 2] == '"':
                chars.append('"')
                index += 2
            else:
                return "".join(chars), index + 1
        else:
            chars.append(code[index])
            index += 1
    return "", -1


def _m_clean(code: str) -> tuple[str, list[str]]:
    """Blank M strings/comments; mask #"quoted ids" as placeholders.

    Returns (cleaned, quoted contents in order); a placeholder looks
    like ``\\x00{i}\\x00``. Unterminated constructs stay verbatim so
    broken input yields more edges (fail closed), never fewer.
    """
    out: list[str] = []
    quoted: list[str] = []
    slots: dict[str, int] = {}
    index, size = 0, len(code)
    while index < size:
        pair = code[index:index + 2]
        if pair == "//":
            end = code.find("\n", index)
            if end == -1:
                break
            out.append(" ")
            index = end
        elif pair == "/*":
            end = code.find("*/", index + 2)
            if end == -1:
                out.append(code[index:])
                break
            out.append(" ")
            index = end + 2
        elif pair == '#"':
            text, end = _m_quoted_content(code, index + 2)
            if end == -1:
                out.append(code[index:])
                break
            if text not in slots:
                slots[text] = len(quoted)
                quoted.append(text)
            out.append(f"\x00{slots[text]}\x00")
            index = end
        elif code[index] == '"':
            end = _m_string_end(code, index + 1)
            if end == -1:
                out.append(code[index:])
                break
            out.append('""')
            index = end
        else:
            out.append(code[index])
            index += 1
    return "".join(out), quoted


def _dax_code(expr: str) -> str:
    """Blank DAX strings/comments; single-quoted spans stay verbatim.

    F13: qualified 'Table'[Name] extraction runs on this, so a
    qualified-looking token inside "..." or a comment adds no edge
    while genuine quoted identifiers survive for matching. The scan
    mirrors _dax_clean exactly (including naive single-quote spans
    so comment markers inside them are not misread); only the
    single-quote emission differs (verbatim instead of blanked).
    """
    out: list[str] = []
    index, size = 0, len(expr)
    while index < size:
        pair = expr[index:index + 2]
        if pair in ("//", "--"):
            end = expr.find("\n", index)
            if end == -1:
                break
            out.append(" ")
            index = end
        elif pair == "/*":
            end = expr.find("*/", index + 2)
            if end == -1:
                out.append(expr[index:])
                break
            out.append(" ")
            index = end + 2
        elif expr[index] == '"':
            end = _m_string_end(expr, index + 1)
            if end == -1:
                out.append(expr[index:])
                break
            out.append('""')
            index = end
        elif expr[index] == "'":
            end = index + 1
            while end < size and expr[end] != "'":
                end += 1
            out.append(expr[index:end + 1] if end < size else expr[index:])
            index = end + 1 if end < size else size
        else:
            out.append(expr[index])
            index += 1
    return "".join(out)


def _dax_clean(expr: str) -> str:
    """Blank DAX strings and comments so only real references remain.

    Handles "..." strings with "" escapes, // and -- line comments, and
    /* */ block comments. Unterminated constructs stay verbatim (fail
    closed: more edges, never fewer).
    """
    out: list[str] = []
    index, size = 0, len(expr)
    while index < size:
        pair = expr[index:index + 2]
        if pair in ("//", "--"):
            end = expr.find("\n", index)
            if end == -1:
                break
            out.append(" ")
            index = end
        elif pair == "/*":
            end = expr.find("*/", index + 2)
            if end == -1:
                out.append(expr[index:])
                break
            out.append(" ")
            index = end + 2
        elif expr[index] == '"':
            end = _m_string_end(expr, index + 1)
            if end == -1:
                out.append(expr[index:])
                break
            out.append('""')
            index = end
        elif expr[index] == "'":
            end = index + 1
            while end < size and expr[end] != "'":
                end += 1
            out.append("''" if end < size else expr[index:])
            index = end + 1 if end < size else size
        else:
            out.append(expr[index])
            index += 1
    return "".join(out)


def _restore(name: str, quoted: list[str]) -> str:
    match = _M_PLACEHOLDER.fullmatch(name)
    if match:
        index = int(match.group(1))
        if index < len(quoted):
            return quoted[index]
    return name


def _whole_word(name: str, code: str) -> bool:
    return re.search(r"(?<![\w#\.])" + re.escape(name) + r"(?![\w\.])",
                     code) is not None


def find_cycles(edges: dict[str, set[str]]) -> list[list[str]]:
    """Depth-first cycle detection; each cycle repeats its start node."""
    visiting: set[str] = set()
    done: set[str] = set()
    stack: list[str] = []
    cycles: list[list[str]] = []

    # Iterative DFS with the exact visiting order of the former recursive
    # version: a legitimately long measure chain (>~1000 deep) must be
    # analyzed, not blocked by Python's recursion limit.
    for root in sorted(edges):
        if root in done:
            continue
        frames = [(root, iter(sorted(edges.get(root, ()))))]
        visiting.add(root)
        stack.append(root)
        while frames:
            node, deps = frames[-1]
            for dep in deps:
                if dep in visiting:
                    cycles.append(stack[stack.index(dep):] + [dep])
                elif dep not in done:
                    visiting.add(dep)
                    stack.append(dep)
                    frames.append((dep, iter(sorted(edges.get(dep, ())))))
                    break
            else:
                frames.pop()
                stack.pop()
                visiting.discard(node)
                done.add(node)
    seen: set[frozenset[str]] = set()
    unique = []
    for cycle in cycles:
        key = frozenset(cycle)
        if key not in seen:
            seen.add(key)
            unique.append(cycle)
    return unique


def _read_table_texts(model_dir: str) -> tuple[dict[str, str], list[str]]:
    """Read every tables/*.tmdl; return (path->text, unreadable paths)."""
    texts: dict[str, str] = {}
    skipped: list[str] = []
    pattern = os.path.join(model_dir, "tables", "*.tmdl")
    for path in sorted(glob.glob(pattern)):
        try:
            with open(path, encoding="utf-8-sig") as handle:
                texts[path] = handle.read()
        except (OSError, ValueError):
            skipped.append(path)
    return texts, skipped


def dax_objects(model_dir: str) -> dict[tuple[str, str, str], str]:
    """Map ``(kind, table, name)`` to full DAX source.

    Nodes stay tuples through edge detection so dotted table or measure
    names can never be mis-split; ``check_model`` renders display labels.
    Extraction is shared with the binding checker (multiline, calculated
    columns, quoted identifiers); unreadable files are skipped here and
    reported by :func:`check_model` coverage.
    """
    objects: dict[tuple[str, str, str], str] = {}
    texts, _ = _read_table_texts(model_dir)
    for path in sorted(texts):
        extracted = extract_objects(texts[path])
        for table, content in extracted["tables"].items():
            for name, expr in content["measures"].items():
                objects[("measure", table, name)] = expr
            for name, expr in content["columns"].items():
                if expr:
                    objects[("column", table, name)] = expr
    return objects


def dax_edges(
        objects: dict[tuple[str, str, str], str]
) -> dict[tuple[str, str, str], set[tuple[str, str, str]]]:
    """Reference edges from qualified and bare ``[Name]`` uses.

    ``'Table'[Name]`` (or bare ``Table[Name]``) resolves exactly, so a
    qualifier can never silently redirect to a same-table lookalike.
    Bare ``[Name]`` prefers the same table, then the first parsed table
    (documented approximation); nothing is silently dropped. Matching is
    case-insensitive like DAX; node ids keep exact case. Strings and
    comments are blanked first so prose adds no edges.
    """
    by_table: dict[tuple[str, str], tuple[str, str, str]] = {}
    for node in objects:
        _kind, table, name = node
        by_table[(table.casefold(), name.casefold())] = node
    edges = {node: set() for node in objects}
    for node, expr in objects.items():
        _kind, table, _name = node
        code = _dax_code(expr)
        remaining = code
        for match in _QUALIFIED.finditer(code):
            qualifier = match.group(1) or match.group(3) or ""
            if match.group(1):
                qualifier = qualifier.replace("''", "'")
            key = (qualifier.casefold(), (match.group(2) or match.group(4)).casefold())
            if key in by_table:
                edges[node].add(by_table[key])
            remaining = remaining.replace(match.group(0), " ", 1)
        clean = _dax_clean(remaining)
        for ref in set(_BARE_REF.findall(clean)):
            key = (table.casefold(), ref.casefold())
            if key in by_table:
                edges[node].add(by_table[key])
            else:
                for (other_table, other_name), found in by_table.items():
                    if other_name == ref.casefold():
                        edges[node].add(found)
                        break
    return edges


def m_queries(model_dir: str) -> dict[str, str]:
    """Map query name to M code (shared expressions + m partitions)."""
    queries: dict[str, str] = {}
    try:
        with open(os.path.join(model_dir, "expressions.tmdl"),
                  encoding="utf-8-sig") as handle:
            shared = handle.read()
    except (OSError, ValueError):
        shared = ""
    for match in _EXPRESSION.finditer(shared):
        name = match.group(2) or match.group(3)
        body = re.sub(r"^\tannotation.*$", "", match.group(4),
                      flags=re.MULTILINE)
        queries[name] = body
    texts, _ = _read_table_texts(model_dir)
    for path in sorted(texts):
        text = texts[path]
        table = _table_name(text)
        if table is None:
            continue
        for match in _PARTITION_M.finditer(text):
            name = match.group(2) or match.group(3)
            queries[f"{table}|{name}"] = match.group(4)
    return queries


_M_TOKEN = re.compile(r"(?<![\w.])(?:let|in)(?![\w.])|[()\[\]{},;]")
_BINDING_LHS = re.compile(r"^\s*(\x00\d+\x00|[A-Za-z_][\w\.]*)\s*=")
_MAX_LET_DEPTH = 64


class _LetNode:
    """Parsed lexical M ``let ... in ...`` scope node."""

    __slots__ = ("bindings", "body_lets", "body_text", "unbound_texts")

    def __init__(
        self,
        bindings: list[tuple[str, str, list[_LetNode]]],
        unbound_texts: list[str],
        body_text: str,
        body_lets: list[_LetNode],
    ) -> None:
        self.bindings = bindings
        self.unbound_texts = unbound_texts
        self.body_text = body_text
        self.body_lets = body_lets


def _parse_let(text: str, start: int, query: str,
               depth_limit: int) -> tuple[_LetNode, int]:
    """Parse one M ``let <bindings> in <body>`` starting just after ``let``."""
    if depth_limit <= 0:
        raise ModelingError(
            f"nested let beyond supported depth in query {query!r}: "
            "unsupported by static scope analysis")
    bindings: list[tuple[str, str, list[_LetNode]]] = []
    unbound_texts: list[str] = []
    cur_chunks: list[str] = []
    cur_lets: list[_LetNode] = []
    bracket_depth = 0
    pos = start
    chunk_start = start
    found_in = False

    def _flush_binding() -> None:
        nonlocal cur_chunks, cur_lets
        combined = " ".join(cur_chunks)
        match = _BINDING_LHS.match(combined)
        if match:
            lhs = match.group(1)
            rhs = combined[match.end():]
            bindings.append((lhs, rhs, cur_lets))
        else:
            if combined.strip():
                unbound_texts.append(combined)
            if cur_lets:
                # Preserve any nested lets in a non-binding fragment so
                # their references/cycles are never silently dropped.
                bindings.append(("", combined, cur_lets))
        cur_chunks = []
        cur_lets = []

    while pos < len(text):
        tok = _M_TOKEN.search(text, pos)
        if tok is None:
            break
        val = tok.group(0)
        if val in "([{":
            bracket_depth += 1
            pos = tok.end()
        elif val in ")]}":
            if bracket_depth == 0:
                raise ModelingError(
                    f"nested let scope end cannot be delimited in query "
                    f"{query!r}: missing `in` before closing {val!r}")
            bracket_depth -= 1
            pos = tok.end()
        elif val == "let":
            cur_chunks.append(text[chunk_start:tok.start()])
            child, end_pos = _parse_let(text, tok.end(), query,
                                        depth_limit - 1)
            cur_lets.append(child)
            pos = end_pos
            chunk_start = end_pos
        elif val == "," and bracket_depth == 0:
            cur_chunks.append(text[chunk_start:tok.start()])
            _flush_binding()
            pos = tok.end()
            chunk_start = tok.end()
        elif val == "in" and bracket_depth == 0:
            cur_chunks.append(text[chunk_start:tok.start()])
            _flush_binding()
            pos = tok.end()
            found_in = True
            break
        else:
            pos = tok.end()

    if not found_in:
        raise ModelingError(
            f"nested let scope end cannot be delimited in query {query!r}: "
            "missing `in` (truncated scope)")

    # Parse the `in` body up to the first depth-0 delimiter (, ) ] } ; in) or EOF.
    body_chunks: list[str] = []
    body_lets: list[_LetNode] = []
    bracket_depth = 0
    chunk_start = pos
    while pos < len(text):
        tok = _M_TOKEN.search(text, pos)
        if tok is None:
            body_chunks.append(text[chunk_start:])
            pos = len(text)
            break
        val = tok.group(0)
        if val in "([{":
            bracket_depth += 1
            pos = tok.end()
        elif val in ")]}":
            if bracket_depth == 0:
                body_chunks.append(text[chunk_start:tok.start()])
                pos = tok.start()
                break
            bracket_depth -= 1
            pos = tok.end()
        elif val in (",", ";", "in") and bracket_depth == 0:
            body_chunks.append(text[chunk_start:tok.start()])
            pos = tok.start()
            break
        elif val == "let":
            body_chunks.append(text[chunk_start:tok.start()])
            child, end_pos = _parse_let(text, tok.end(), query,
                                        depth_limit - 1)
            body_lets.append(child)
            pos = end_pos
            chunk_start = end_pos
        else:
            pos = tok.end()

    if bracket_depth != 0:
        raise ModelingError(
            f"unbalanced brackets in nested let body of query {query!r}: "
            "unsupported by static scope analysis")

    return _LetNode(bindings, unbound_texts, " ".join(body_chunks),
                    body_lets), pos


def _parse_m_root(clean: str, query: str) -> tuple[str, list[_LetNode]]:
    """Parse top-level M expression into non-let text and nested LetNodes."""
    chunks: list[str] = []
    lets: list[_LetNode] = []
    pos = 0
    chunk_start = 0
    while pos < len(clean):
        tok = _M_TOKEN.search(clean, pos)
        if tok is None:
            chunks.append(clean[chunk_start:])
            break
        if tok.group(0) == "let":
            chunks.append(clean[chunk_start:tok.start()])
            node, end_pos = _parse_let(clean, tok.end(), query, _MAX_LET_DEPTH)
            lets.append(node)
            pos = end_pos
            chunk_start = end_pos
        else:
            pos = tok.end()
    return " ".join(chunks), lets


def _region_refs(text: str, bare: str, quoted: list[str]) -> bool:
    """Whether a scope region references a query (word or quoted id)."""
    if _whole_word(bare, text):
        return True
    matches = [match.group(0) for match in _M_PLACEHOLDER.finditer(text)]
    return any(_restore(placeholder, quoted) == bare
               for placeholder in matches)


def _collect_lexical_regions(
    node: _LetNode,
    ancestors: set[str],
    quoted: list[str],
    regions: list[tuple[str, set[str]]],
) -> None:
    """Collect (text, bound_restored_names) regions for a LetNode subtree."""
    local_bound = {
        _restore(lhs, quoted)
        for lhs, _rhs, _children in node.bindings
        if lhs
    }
    scope = ancestors | local_bound
    for _lhs, rhs, children in node.bindings:
        if rhs.strip():
            regions.append((rhs, scope))
        for child in children:
            _collect_lexical_regions(child, scope, quoted, regions)
    for text in node.unbound_texts:
        if text.strip():
            regions.append((text, scope))
    if node.body_text.strip():
        regions.append((node.body_text, scope))
    for child in node.body_lets:
        _collect_lexical_regions(child, scope, quoted, regions)


def _collect_local_free_regions(
    node: _LetNode,
    shadowed: set[str],
    out: list[tuple[str, set[str]]],
) -> None:
    """Collect (text, shadowed_raw_names) regions inside a nested LetNode."""
    local_raw = {lhs for lhs, _rhs, _children in node.bindings if lhs}
    inner_shadowed = shadowed | local_raw
    for _lhs, rhs, children in node.bindings:
        if rhs.strip():
            out.append((rhs, inner_shadowed))
        for child in children:
            _collect_local_free_regions(child, inner_shadowed, out)
    for text in node.unbound_texts:
        if text.strip():
            out.append((text, inner_shadowed))
    if node.body_text.strip():
        out.append((node.body_text, inner_shadowed))
    for child in node.body_lets:
        _collect_local_free_regions(child, inner_shadowed, out)


def m_edges(queries: dict[str, str]) -> dict[str, set[str]]:
    """Query-reference edges; literals/comments blanked, #"ids" matched.

    Lexical scope resolves recursively across arbitrarily nested balanced
    ``let ... in ...`` expressions (such as ``List.Transform(..., (p) =>
    let ... in [...])``). Each ``let`` binds its own names throughout its
    bindings and ``in`` body while preserving outer/trailing references as
    global edges. Unbalanced brackets, missing ``in`` clauses, and depths
    exceeding the static guard raise ModelingError instead of mis-resolving.
    """
    edges: dict[str, set[str]] = {name: set() for name in queries}
    for name, code in queries.items():
        clean, quoted = _m_clean(code)
        root_text, root_lets = _parse_m_root(clean, name)
        regions: list[tuple[str, set[str]]] = []
        if root_text.strip():
            regions.append((root_text, set()))
        for node in root_lets:
            _collect_lexical_regions(node, set(), quoted, regions)
        for candidate in queries:
            bare = candidate.split("|")[-1]
            for text, bound in regions:
                if bare in bound:
                    continue
                if _region_refs(text, bare, quoted):
                    edges[name].add(candidate)
                    break
    return edges


class ModelingError(ValueError):
    """Static model analysis hit an explicitly unsupported construct."""


def _let_node_cycles(node: _LetNode, quoted: list[str],
                     found: list[list[str]]) -> None:
    """Find local binding cycles in this LetNode and every nested LetNode."""
    names = {lhs for lhs, _rhs, _children in node.bindings if lhs}
    if names:
        edges: dict[str, set[str]] = {name: set() for name in names}
        for lhs, rhs, children in node.bindings:
            if not lhs:
                continue
            for candidate in names:
                if _whole_word(candidate, rhs):
                    edges[lhs].add(candidate)
            child_regions: list[tuple[str, set[str]]] = []
            for child in children:
                _collect_local_free_regions(child, set(), child_regions)
            for region_text, shadowed in child_regions:
                for candidate in names:
                    if candidate in shadowed:
                        continue
                    if _whole_word(candidate, region_text):
                        edges[lhs].add(candidate)
        for cycle in find_cycles(edges):
            found.append([_restore(item, quoted) for item in cycle])
    for _lhs, _rhs, children in node.bindings:
        for child in children:
            _let_node_cycles(child, quoted, found)
    for child in node.body_lets:
        _let_node_cycles(child, quoted, found)


def within_let_cycles(code: str) -> list[list[str]]:
    """Cycles between bindings inside a query's ``let`` blocks (nested-aware).

    Operates on comment/string-blanked code so ``in`` inside literals
    cannot truncate scope; #"quoted binding names" round-trip through
    placeholders and are restored in reported cycles. Recursively analyzes
    nested ``let ... in ...`` scopes (including outer-sibling references
    inside nested lets, while honoring inner shadowing) and raises
    ModelingError on malformed, truncated, or unbalanced let structures.
    """
    clean, quoted = _m_clean(code)
    _root_text, root_lets = _parse_m_root(clean, "<query>")
    found: list[list[str]] = []
    for node in root_lets:
        _let_node_cycles(node, quoted, found)
    return found


def _tables_parsed(model_dir: str) -> int:
    """Count table files with a readable table declaration."""
    count = 0
    texts, _ = _read_table_texts(model_dir)
    for path in sorted(texts):
        if _table_name(texts[path]) is not None:
            count += 1
    return count


def _coverage(model_dir: str) -> dict:
    """Report which model files parsed; skipped files block the gate.

    TMDL extractor issues (orphans, unterminated spans, unclosed
    backticks, empty names) also break completeness: a narrowed graph
    must block instead of passing clean.
    """
    texts, skipped = _read_table_texts(model_dir)
    unparsed = [path for path in sorted(texts)
                if _table_name(texts[path]) is None]
    extract_issues: list[dict] = []
    for path in sorted(texts):
        for issue in extract_objects(texts[path])["issues"]:
            extract_issues.append({"part": path, **issue})
    shared = os.path.join(model_dir, "expressions.tmdl")
    shared_text = ""
    if os.path.isfile(shared):
        try:
            with open(shared, encoding="utf-8-sig") as handle:
                shared_text = handle.read()
        except (OSError, ValueError):
            skipped = [*skipped, shared]
            shared_text = ""
        for issue in extract_objects(shared_text)["issues"]:
            extract_issues.append({"part": "expressions.tmdl", **issue})
    if shared_text:
        # S05: every declared shared expression must be extracted;
        # dropped declarations block instead of passing narrowed.
        declared = {(match.group(2) or match.group(3))
                    for match in _EXPRESSION_ANY.finditer(shared_text)}
        extracted = {(match.group(2) or match.group(3))
                     for match in _EXPRESSION.finditer(shared_text)}
        missing = sorted(declared - extracted)
        if missing:
            extract_issues.append({"part": "expressions.tmdl",
                                   "rule": "unextracted_expression",
                                   "names": missing})
    for path in sorted(texts):
        # S05: same accounting for m partitions; non-m partition
        # kinds are unsupported for cycle purposes and block.
        declared = {(match.group(2) or match.group(3))
                    for match in _PARTITION_ANY.finditer(texts[path])}
        extracted = {(match.group(2) or match.group(3))
                     for match in _PARTITION_M.finditer(texts[path])}
        missing = sorted(declared - extracted)
        if missing:
            extract_issues.append({"part": path,
                                   "rule": "unextracted_partition",
                                   "names": missing})
    return {"parsed": sorted(texts), "skipped": sorted(skipped),
            "unparsed": sorted(unparsed),
            "extract_issues": extract_issues,
            "complete": not skipped and not unparsed and not extract_issues}


def check_model(model_dir: str) -> dict:
    """Run the static gate; raises OSError when the folder is unreadable.

    ``tables``/``dax_objects``/``m_queries`` count what was actually
    parsed: an empty folder reports ``acyclic: true`` with zero counts,
    which callers must read as "nothing to check", not as a clean bill.
    Any present-but-unreadable or table-less file raises ``OSError`` so
    partial parses block instead of passing narrowed.
    """
    if not os.path.isdir(model_dir):
        raise OSError(f"model folder not found: {model_dir}")
    coverage = _coverage(model_dir)
    if not coverage["complete"]:
        raise OSError("model parse coverage incomplete: "
                      f"skipped={coverage['skipped']} "
                      f"unparsed={coverage['unparsed']} "
                      f"extract_issues={coverage['extract_issues']}")
    tables = _tables_parsed(model_dir)
    dax = dax_objects(model_dir)
    queries = m_queries(model_dir)
    try:
        dax_loops = [[f"{kind}:{table}.{name}" for kind, table, name in cycle]
                     for cycle in find_cycles(dax_edges(dax))]
        m_loops = find_cycles(m_edges(queries))
        let_loops = []
        for name, code in sorted(queries.items()):
            for cycle in within_let_cycles(code):
                let_loops.append({"query": name, "cycle": cycle})
    except RecursionError as exc:
        raise OSError("Reference graph too deep to analyze") from exc
    return {"model_dir": model_dir,
            "tables": tables,
            "dax_objects": len(dax),
            "m_queries": len(queries),
            "dax_cycles": dax_loops,
            "m_cycles": m_loops,
            "let_cycles": let_loops,
            "acyclic": not (dax_loops or m_loops or let_loops),
            "coverage": coverage}
