"""Bounded independent DAX answer probes for design, not visual-query parity.

Compile simple source-bound group/measure questions, deduplicate identical
questions across pages, and hash complete results locally. Never execute
arbitrary DAX supplied by PBIR, reconstruct undocumented interaction state,
or use these observations as a capture-reuse attestation.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from ..pbir import read_report_files

METHOD = "modeling-mcp:design-scoped-answers-v1"
MAX_QUESTIONS = 32
MAX_GROUPS = 2
MAX_MEASURES = 8
MAX_RESULT_ROWS = 256
MAX_ANSWER_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Question:
    groups: tuple[tuple[str,str], ...]
    measures: tuple[tuple[str,str], ...]

    def query(self) -> tuple[str, tuple[str,...]]:
        def ref(pair):
            table, field = pair
            return "'" + table.replace("'", "''") + "'[" + field + "]"
        groups = [ref(pair) for pair in self.groups]
        # Distinct internal aliases for group and measure output.
        g = [f"__vqs_g{i}" for i in range(len(groups))]
        m = [f"__vqs_m{i}" for i in range(len(self.measures))]
        measures = [f'"{alias}", {ref(pair)}' for alias,pair in zip(m,self.measures,strict=True)]
        if not groups:
            return "EVALUATE ROW(" + ", ".join(measures) + ")", tuple(m)
        summarized = "SUMMARIZECOLUMNS(" + ", ".join(groups+measures) + ")"
        projections = [f'"{alias}", {expr}' for alias,expr in zip(g,groups,strict=True)]
        projections += [f'"{alias}", [{alias}]' for alias in m]
        projected = "SELECTCOLUMNS(" + summarized + ", " + ", ".join(projections) + ")"
        order = ", ".join(f"[{alias}], ASC" for alias in g)
        # One sentinel row beyond the bound; a large result is UNKNOWN,
        # not a sampled result silently treated as a complete answer.
        # Include the cardinality of the full independent answer in the
        # returned rows. The vendor could otherwise silently omit rows
        # without an explicit truncation flag.
        dax = (f"EVALUATE VAR __vqs_answer = {projected} RETURN "
               f'ADDCOLUMNS(TOPN({MAX_RESULT_ROWS+1}, __vqs_answer, {order}), '
               '"__vqs_count", COUNTROWS(__vqs_answer))')
        return dax, tuple(g+m+["__vqs_count"])


def _identifier(value):
    return (isinstance(value,str) and 0<len(value)<=256
            and not any(ord(ch)<32 or ch=="]" for ch in value))


def _projection(field):
    if not isinstance(field,dict) or len(field)!=1:
        return None
    kind, body = next(iter(field.items()))
    if kind not in ("Column","Measure") or not isinstance(body,dict) or set(body)!={"Expression","Property"}:
        return None
    expression = body["Expression"]
    if not isinstance(expression,dict) or set(expression)!={"SourceRef"}:
        return None
    source = expression["SourceRef"]
    if not isinstance(source,dict) or set(source)!={"Entity"}:
        return None
    pair = source["Entity"],body["Property"]
    return (kind,pair) if all(_identifier(v) for v in pair) else None


def compile_questions(report):
    """Return unique supported questions and explicit coverage accounting."""
    found=read_report_files(report)
    if found["issues"]:
        return [], {"supported_visuals":0,"unsupported_visuals":len(found["visuals"]),
                    "unique_questions":0,"omitted_questions":0}
    questions={}
    unsupported=0
    for target,doc in sorted(found["visuals"].items()):
        v=doc.get("visual",{})
        if not isinstance(v,dict) or doc.get("isHidden") is True or doc.get("parentGroupName"):
            unsupported+=1
            continue
        query=v.get("query")
        if query is None:
            continue
        state=query.get("queryState") if isinstance(query,dict) else None
        if not isinstance(state,dict) or not state:
            unsupported+=1
            continue
        groups,measures=set(),set()
        valid=True
        for role in state.values():
            projections=role.get("projections") if isinstance(role,dict) else None
            if not isinstance(projections,list):
                valid=False
                break
            for item in projections:
                if not isinstance(item,dict) or item.get("active") is False:
                    valid=False
                    break
                result=_projection(item.get("field"))
                if result is None:
                    valid=False
                    break
                kind,pair=result
                (groups if kind=="Column" else measures).add(pair)
        if not valid or not measures or len(groups)>MAX_GROUPS or len(measures)>MAX_MEASURES:
            unsupported+=1
            continue
        q=Question(tuple(sorted(groups)),tuple(sorted(measures)))
        questions.setdefault(q,[]).append(target)
    # First cover as many distinct visuals as possible per query; prefer
    # scalar answers on ties. Stable across source-only presentation edits.
    ordered=sorted(questions,key=lambda q:(-len(questions[q]),len(q.groups),q.groups,q.measures))
    selected=ordered[:MAX_QUESTIONS]
    return selected, {"supported_visuals":sum(len(questions[q]) for q in selected),
                      "unsupported_visuals":unsupported+sum(len(questions[q]) for q in ordered[MAX_QUESTIONS:]),
                      "unique_questions":len(selected),
                      "omitted_questions":len(ordered)-len(selected)}


def observe_questions(report, execute, records, canonical):
    """Return a digest of complete independent answers, and honest coverage.

    Abort on transport/query error; never convert an unknown answer into a
    matching digest. Over-bound/empty answers are counted as unobserved.
    """
    questions,coverage=compile_questions(report)
    observed=[]
    unknown=0
    used=0
    for question in questions:
        dax,aliases=question.query()
        payload=execute(dax,MAX_RESULT_ROWS+2)
        rows=records(payload,aliases,MAX_RESULT_ROWS+1)
        if question.groups:
            totals={row[-1] for row in rows}
            if (not rows or len(totals)!=1 or type(rows[0][-1]) is not int
                    or rows[0][-1]!=len(rows) or len(rows)>MAX_RESULT_ROWS):
                unknown+=1
                continue
            rows=[row[:-1] for row in rows]
        elif len(rows)!=1:
            unknown+=1
            continue
        if not any(value is not None for row in rows for value in row[len(question.groups):]):
            unknown+=1
            continue
        hashes=[]
        for row in rows:
            raw=canonical(row)
            used+=len(raw)
            if used>MAX_ANSWER_BYTES:
                from .snapshot import SnapshotLimitError
                raise SnapshotLimitError("scoped answer aggregate byte budget exceeded")
            hashes.append(hashlib.sha256(raw).hexdigest())
        hashes.sort()
        observed.append([hashlib.sha256(dax.encode("utf-8")).hexdigest(),len(rows),
                         hashlib.sha256(canonical(hashes)).hexdigest()])
    coverage.update(observed_questions=len(observed),unknown_questions=unknown)
    if not observed:
        return None,coverage
    return hashlib.sha256(canonical([METHOD,coverage,observed])).hexdigest(),coverage
