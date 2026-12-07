"""Paired source-geometry engineering benchmark, not native visual QA.

No PBIR writes. Reference geometry is existing Contoso source, not a
claim that the source is perfect. Kiwi is benchmark-only.
"""
import copy
import itertools
import json
import math
import os
import random
import statistics
import time
from pathlib import Path

import kiwisolver as kiwi

from vqs.repair.spacing_repair import (
    _invariants_hold, _layout_improves, _role, solve_spacing_repairs,
)
from vqs.visual.spacing_audit import _read_composition, audit_spacing

KEYS = ("x", "y", "width", "height")
PAGES = ("Executive_overview", "Markets_drivers", "Products_brands")


def edges(r):
    return r["x"], r["y"], r["x"] + r["width"], r["y"] + r["height"]


def rect(e):
    return dict(zip(KEYS, (e[0], e[1], e[2]-e[0], e[3]-e[1])))


def coords(page):
    return {v["visual"]: {k: v["position"][k] for k in KEYS}
            for v in page["visuals"]}


def eligible(page):
    return {v["visual"] for v in page["visuals"]
            if not v.get("parent_group") and _role(v.get("type"))
            in ("card", "chart", "table")}


def nearest(x, anchors):
    if not anchors:
        return x
    a = min(anchors, key=lambda a: (abs(x-a), a))
    return a if abs(a-x) <= 6 else x


def peer_candidate(before, movable, anchors):
    return {i: rect(tuple(nearest(x, anchors[j]) for j, x in enumerate(edges(r))))
            if i in movable else r.copy() for i, r in before.items()}


def solver_candidate(before, movable, anchors, width, height):
    solver = kiwi.Solver()
    vs = {}
    for i, r in before.items():
        e = edges(r)
        if i not in movable:
            vs[i] = e
            continue
        v = vs[i] = [kiwi.Variable(f"{i}-{j}") for j in range(4)]
        for j, (z, x) in enumerate(zip(v, e)):
            solver.addConstraint(z >= max(0, x-10))
            solver.addConstraint(z <= min((width, height, width, height)[j], x+10))
            solver.addConstraint((z == x) | kiwi.strength.weak)
            a = nearest(x, anchors[j])
            if a != x:
                solver.addConstraint((z == a) | kiwi.strength.strong)
        solver.addConstraint(v[2]-v[0] >= max(30, r["width"]-12))
        solver.addConstraint(v[3]-v[1] >= max(30, r["height"]-12))
    for i, j in itertools.combinations(before, 2):
        if i not in movable and j not in movable:
            continue
        a, b = edges(before[i]), edges(before[j])
        av, bv = vs[i], vs[j]
        gap, left, right, oa, ob = max([
            (b[0]-a[2], av[2], bv[0], (a[1],a[3]), (b[1],b[3])),
            (a[0]-b[2], bv[2], av[0], (a[1],a[3]), (b[1],b[3])),
            (b[1]-a[3], av[3], bv[1], (a[0],a[2]), (b[0],b[2])),
            (a[1]-b[3], bv[3], av[1], (a[0],a[2]), (b[0],b[2])),
        ], key=lambda t: t[0])
        solver.addConstraint(left <= right)
        if (i in movable and j in movable and 10 <= gap <= 22
                and min(oa[1],ob[1])-max(oa[0],ob[0]) >=
                .65*min(oa[1]-oa[0],ob[1]-ob[0])):
            solver.addConstraint((right-left == 16) | kiwi.strength.medium)
    solver.updateVariables()
    return {i: rect(tuple(z.value() for z in v)) if i in movable
            else before[i].copy() for i, v in vs.items()}


def rmse(result, reference, movable):
    return math.sqrt(statistics.mean(
        (a-b)**2 for i in movable for a,b in zip(edges(result[i]), edges(reference[i]))))


def run():
    report = Path("examples/contoso-retail/Contoso Retail.Report")
    pages = {p["page"]: p for p in _read_composition(report) if p["page"] in PAGES}
    assert set(pages) == set(PAGES), list(pages)
    refs = {p: coords(page) for p,page in pages.items()}
    moving = {p: eligible(page) for p,page in pages.items()}
    assert all(moving.values()), moving
    samples = []
    rng = random.Random(215)
    for jitter in (5,8,12,16):
        for p,page in pages.items():
            anchors = [sorted(set.intersection(*[
                {edges(refs[q][i])[j] for i in moving[q]} for q in PAGES if q != p
            ])) for j in range(4)]
            for trial in range(10):
                noisy = {i: rect(tuple(x+rng.uniform(-jitter,jitter) for x in edges(r)))
                         if i in moving[p] else r.copy() for i,r in refs[p].items()}
                sample = copy.deepcopy(page)
                for v in sample["visuals"]:
                    v["position"].update(noisy[v["visual"]])
                start = time.perf_counter()
                audit = audit_spacing([sample])
                edits, held = solve_spacing_repairs([sample], audit)
                prod = copy.deepcopy(noisy)
                for e in edits:
                    assert e["page"] == p and e["path"][0] == "position"
                    prod[e["visual"]][e["path"][1]] = e["new"]
                prod_ms = (time.perf_counter()-start)*1000
                start = time.perf_counter()
                peer = peer_candidate(noisy,moving[p],anchors)
                peer_ms = (time.perf_counter()-start)*1000
                start = time.perf_counter()
                infeasible = False
                try:
                    solver = solver_candidate(noisy,moving[p],anchors,page["width"],page["height"])
                except kiwi.UnsatisfiableConstraint:
                    solver = noisy
                    infeasible = True
                solver_ms = (time.perf_counter()-start)*1000
                for name, result, ms in (("vqs",prod,prod_ms),("peer",peer,peer_ms),
                                         ("kiwi",solver,solver_ms)):
                    start = time.perf_counter()
                    locks = all(result[i] == noisy[i] for i in noisy if i not in moving[p])
                    safe, _ = _invariants_hold(noisy,result,page["width"],page["height"])
                    improves, _ = _layout_improves(sample,noisy,result,require_strict=True)
                    accepted = locks and safe and improves
                    guard_ms = (time.perf_counter()-start)*1000
                    samples.append({
                        "page":p,"jitter":jitter,"trial":trial,"method":name,
                        "input_rmse":rmse(noisy,refs[p],moving[p]),
                        "raw_rmse":rmse(result,refs[p],moving[p]),
                        "guarded_rmse":rmse(result if accepted else noisy,refs[p],moving[p]),
                        "accepted":accepted,"invariants":safe,"locks":locks,
                        "proposal_ms":ms,"guard_ms":guard_ms,
                        "infeasible":name=="kiwi" and infeasible,
                        "production_held_count":len(held) if name=="vqs" else None,
                    })
    summary = {}
    for name in ("vqs","peer","kiwi"):
        rows = [r for r in samples if r["method"] == name]
        summary[name] = {
            "scenarios":len(rows),
            "accepted":sum(r["accepted"] for r in rows),
            "invariant_failures":sum(not r["invariants"] for r in rows),
            "lock_failures":sum(not r["locks"] for r in rows),
            "infeasible":sum(r["infeasible"] for r in rows),
            **{key:round(statistics.mean(r[key] for r in rows),4)
               for key in ("input_rmse","raw_rmse","guarded_rmse","proposal_ms","guard_ms")},
        }
    payload = {"reference":"unmodified fixture geometry, not ideal layout",
               "seed":215,"source_commit":os.getenv("GITHUB_SHA"),
               "summary":summary,"samples":samples}
    Path(os.getenv("LAYOUT_OUT","layout-benchmark.json")).write_text(json.dumps(payload,indent=2))
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    run()
